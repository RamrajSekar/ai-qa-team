"""Append-only version-linked results. No browser, provider, secrets or legacy queue."""
import asyncio
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.models.test_result import ManualExecutionInput, TestResult
from app.services.approved_visual_run import digest
from app.services.project_browser_plan import available as project_automation_available
from app.services.test_design_review import TestDesignReview


def expectations(case):
    return ([{"id": f"step:{i}", "text": step["expected"]} for i, step in enumerate(case.get("procedure", [])) if step.get("expected", "").strip()]
        + [{"id": f"assertion:{i}", "text": text} for i, text in enumerate(case.get("assertions", [])) if text.strip()])


def validate_step_results(step_results, case, verdict, verified_steps):
    procedure = case["procedure"]
    if len(step_results) != len(procedure):
        raise HTTPException(422, "Record one result for every step in the pinned test case.")
    if "blocked" in step_results:
        derived = "blocked"
    elif "failed" in step_results:
        derived = "failed"
    elif all(result == "passed" for result in step_results):
        derived = "passed"
    else:
        derived = None
    if (derived and verdict != derived) or (derived is None and verdict not in ("needs_review", "cancelled")):
        raise HTTPException(422, "The overall result must match the recorded step results.")
    passed_expectations = {f"step:{index}" for index, step in enumerate(procedure)
                           if step["expected"].strip() and step_results[index] == "passed"}
    if verified_steps != passed_expectations:
        raise HTTPException(422, "Confirm the approved expectations for the steps marked Pass.")


class TestResults:
    def __init__(self, database):
        self.db = database

    async def case_exists(self, project, case):
        if not await self.db["testcases"].find_one({"project_id": project, "testcase_id": case}):
            raise HTTPException(404, "Test case not found in this project.")

    @staticmethod
    def public(record):
        return TestResult.model_validate({key: value for key, value in record.items() if key in TestResult.model_fields}).model_dump()

    async def eligible(self, project, case, *, allow_archived=False):
        try:
            state = await TestDesignReview(self.db).state(project, case)
        except HTTPException as exc:
            if exc.status_code not in (403, 409): raise
            return None, "Enable test design review and approve a current test design before recording results."
        if state.get("archived") and not allow_archived:
            return None, "This case is archived. Remove it from the new execution."
        version = next((v for v in state["versions"] if v["version_id"] == state["active_version_id"] and v["status"] == "approved"), None)
        if not version or state["review_required"]:
            return None, (state.get("context_error") or
                          "Review and approve the current test design before running this case.")
        return version, None

    async def history(self, project, case, skip=0):
        await self.case_exists(project, case)
        version, reason = await self.eligible(project, case)
        rows = await self.db["test_results"].find({"project_id": project, "testcase_id": case}).sort([("recorded_at", -1), ("_id", -1)]).skip(skip).limit(21).to_list(21)
        environments = await self.db["environments"].find({"project_id": project}, {"env_id": 1, "name": 1, "env_type": 1}).limit(100).to_list(100)
        return {"eligible_version": ({"version_id": version["version_id"], "case": version["case"], "expectations": expectations(version["case"])} if version else None),
                "reason": reason, "records": [self.public(row) for row in rows[:20]], "has_more": len(rows) > 20,
                "environments": [{"env_id": env["env_id"], "name": env.get("name") or env.get("env_type") or env["env_id"]} for env in environments if env.get("env_id")]}

    async def summaries(self, project, case_ids):
        # One aggregation, scoped before grouping; never load another project's results.
        pipeline = [{"$match": {"project_id": project, "testcase_id": {"$in": case_ids}}},
                    {"$sort": {"recorded_at": -1, "_id": -1}},
                    {"$group": {"_id": {"case": "$testcase_id", "mode": "$mode"}, "latest": {"$first": "$$ROOT"}}}]
        rows = await self.db["test_results"].aggregate(pipeline).to_list(100)
        summaries = await TestDesignReview(self.db).saved_approval_summaries(project, case_ids)
        result = {case: {"manual": None, "automated": None, "approved_version_id": None, "design_status": None} for case in case_ids}
        for case, summary in summaries.items():
            result[case].update(summary)
        for row in rows:
            record = row["latest"]
            if record["mode"] in ("manual", "automated"):
                result[record["testcase_id"]][record["mode"]] = {
                    **{key: record[key] for key in ("run_id", "mode", "verdict", "recorded_at")},
                    "version_id": record["specification"]["version_id"], "execution_id": record.get("execution_id"),
                    "executor_display_name": record.get("executor_display_name"),
                }
        return result

    @staticmethod
    def specification(version):
        context = version.get("context", {})
        return {"version_id": version["version_id"], "content_digest": version["content_digest"], "case": version["case"],
                "approved_by": version.get("approved_by"), "approved_at": version.get("approved_at"),
                "approved_by_display_name": version.get("approved_by_display_name"), "approved_by_project_role": version.get("approved_by_project_role"),
                "approval_policy": version.get("approval_policy"),
                **{field: context.get(field) for field in ("design_basis", "story_id", "scenario_id", "knowledge_version_id", "story_analysis_id")}}

    async def environment(self, project, env_id):
        if not env_id: return None
        env = await self.db["environments"].find_one({"project_id": project, "env_id": env_id}, {"env_id": 1, "name": 1, "env_type": 1, "revision": 1})
        if not env: raise HTTPException(404, "Environment not found in this project.")
        return {field: env.get(field) for field in ("env_id", "name", "env_type", "revision")}

    async def create_execution(self, project, actor, payload):
        key = digest(["manual-execution-v1", project, actor, payload.idempotency_key])
        fingerprint = digest(payload.model_dump())
        existing = await self.db["manual_test_executions"].find_one({"_id": key, "project_id": project})
        if existing:
            if existing["request_digest"] != fingerprint: raise HTTPException(409, "This execution save key was used with different content.")
            return {"execution_id": existing["execution_id"]}
        manifest = await self.prepare_manual_execution(project, payload)
        record = {"_id": key, "execution_id": uuid4().hex, "schema_version": "manual-execution-v1", "project_id": project,
                  "manifest": manifest, "manifest_digest": digest(manifest), "created_by": actor,
                  "created_at": datetime.now(timezone.utc).isoformat(), "request_digest": fingerprint}
        try: await self.db["manual_test_executions"].insert_one(record)
        except DuplicateKeyError:
            existing = await self.db["manual_test_executions"].find_one({"_id": key, "project_id": project})
            if not existing or existing["request_digest"] != fingerprint: raise HTTPException(409, "Execution save conflicted. Refresh before retrying.") from None
            record = existing
        return {"execution_id": record["execution_id"]}

    async def check_manual_cases(self, project, cases):
        if len({item.testcase_id for item in cases}) != len(cases):
            raise HTTPException(422, "Select each case once.")

        async def check_case(selected):
            try:
                version, reason = await self.eligible(project, selected.testcase_id)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                version, reason = None, "This test case is no longer available in the project."
            if version and version["version_id"] != selected.version_id:
                version, reason = None, "Approval changed. Refresh the Test Cases list and select the current version."
            return selected, version, reason

        return await asyncio.gather(*(check_case(item) for item in cases))

    @staticmethod
    def manual_case_status(checks):
        return [{**selected.model_dump(), "issues": [] if version else [reason or "The case needs a current approval."]}
                for selected, version, reason in checks]

    async def prepare_manual_execution(self, project, payload):
        if not payload.title.strip() or not payload.release_cycle.strip():
            raise HTTPException(422, "Enter a title and Release/Cycle details.")
        checks = await self.check_manual_cases(project, payload.cases)
        if any(not version for _, version, _ in checks):
            raise HTTPException(409, {"message": "Some selected cases need review before execution.",
                                      "cases": self.manual_case_status(checks)})
        pinned = [{"testcase_id": selected.testcase_id, "specification": self.specification(version)}
                  for selected, version, _ in checks]
        return {"title": payload.title.strip(), "release_cycle": payload.release_cycle.strip(), "mode": "manual", "adapter": "human-report-v1",
                    "environment": await self.environment(project, payload.environment_id), "cases": pinned}

    async def execution_record(self, project, execution_id):
        execution = await self.db["manual_test_executions"].find_one({"project_id": project, "execution_id": execution_id})
        if not execution: raise HTTPException(404, "Test execution not found in this project.")
        return execution

    async def clone_execution(self, project, source, actor, payload, *, can_automate):
        from app.config import settings
        from app.services.automated_executions import AutomatedExecutionInput, AutomatedExecutions, POLICY

        old = source["manifest"]
        automated = old.get("mode") == "automated"
        if automated and not project_automation_available():
            raise HTTPException(404, "Test execution not found in this project.")
        if automated and not can_automate:
            raise HTTPException(403, "Project administrator access required.")
        rows = self.db["manual_test_executions"]
        scope = {"_id": digest(["clone-execution-v1", project, source["execution_id"], actor, payload.idempotency_key]),
                 "project_id": project}
        fingerprint = digest(payload.model_dump(exclude={"idempotency_key"}))
        existing = await rows.find_one(scope)
        if existing:
            if existing["manifest"]["mode"] == "automated" and not can_automate:
                raise HTTPException(403, "Project administrator access required.")
            return AutomatedExecutions.match(existing, fingerprint)
        fields = {**payload.model_dump(), "environment_id": (old.get("environment") or {}).get("env_id"),
                  "cases": [{"testcase_id": item["testcase_id"], "version_id": item["specification"]["version_id"]}
                            for item in old["cases"]]}
        if automated:
            manifest, states = await AutomatedExecutions(self.db).prepare(project, AutomatedExecutionInput(
                **fields, browser=old["browser"], credential_role=old.get("credential_role")))
            if any(state["verdict"] is not None for state in states):
                raise HTTPException(409, "A case is no longer ready for automation. Review it before cloning this execution.")
            mode_fields = {"schema_version": POLICY, "case_runs": states,
                           "manifest_digest": digest([project, manifest], settings.jwt_secret_key.encode())}
        else:
            manifest = await self.prepare_manual_execution(project, ManualExecutionInput(**fields))
            mode_fields = {"schema_version": "manual-execution-v1", "manifest_digest": digest(manifest)}
        record = {**scope, **mode_fields, "execution_id": uuid4().hex, "manifest": manifest, "lifecycle": "not_started",
                  "created_by": actor, "created_at": datetime.now(timezone.utc).isoformat(), "request_digest": fingerprint,
                  "cloned_from_execution_id": source["execution_id"]}
        try:
            await rows.insert_one(record)
        except DuplicateKeyError:
            record = await rows.find_one(scope)
            if record and record["manifest"]["mode"] == "automated" and not can_automate:
                raise HTTPException(403, "Project administrator access required.") from None
        return AutomatedExecutions.match(record, fingerprint)

    async def execution(self, project, execution_id):
        execution = await self.execution_record(project, execution_id)
        if execution["manifest"].get("mode") == "automated":
            if not project_automation_available():
                raise HTTPException(404, "Test execution not found in this project.")
            from app.services.automated_executions import summarize
            _, completed = summarize(execution)
            manifest = {key: value for key, value in execution["manifest"].items() if key not in {
                "credential_id", "device_id", "browserstack_account", "browserstack_connection_revision",
            }}
            manifest["cases"] = [{key: value for key, value in case.items() if key != "plan"}
                                 for case in manifest["cases"]]
            runs = []
            for run in execution["case_runs"]:
                result = {key: value for key, value in run.items() if key != "automatic_snapshot"}
                if run.get("automatic_snapshot"):
                    result["automatic_snapshot_available"] = True
                runs.append(result)
            return {"execution_id": execution_id, "manifest": manifest, "results": [],
                    "manifest_digest": execution["manifest_digest"],
                    "case_runs": runs, "completed_count": completed, "lifecycle": execution["lifecycle"],
                    "browser_hold": execution.get("browser_hold") if execution["lifecycle"] == "running" else None,
                    "mode_locked": bool(execution.get("mode_locked") or execution.get("dispatch_requested_by"))}
        records = await self.db["test_results"].find({"project_id": project, "execution_id": execution_id}).limit(10).to_list(10)
        public = {key: execution[key] for key in ("execution_id", "schema_version", "project_id", "manifest", "manifest_digest", "created_by", "created_at")}
        count = len(records)
        public.update({"results": [self.public(row) for row in records], "expectations": {item["testcase_id"]: expectations(item["specification"]["case"]) for item in execution["manifest"]["cases"]}, "completed_count": count,
                       "lifecycle": "completed" if count == len(execution["manifest"]["cases"]) else "in_progress" if count else "not_started"})
        if project_automation_available():
            public["mode_locked"] = bool(count or execution.get("mode_locked"))
        return public

    async def executions(self, project, skip):
        query = {"project_id": project}
        if not project_automation_available():
            query["manifest.mode"] = "manual"
        rows = await self.db["manual_test_executions"].find(query).sort([("created_at", -1), ("_id", -1)]).skip(skip).limit(21).to_list(21)
        page = rows[:20]
        ids = [row["execution_id"] for row in page]
        # At most 20 executions x 10 selected cases; one scoped, projected read.
        results = await self.db["test_results"].find(
            {"project_id": project, "execution_id": {"$in": ids}, "mode": "manual"},
            {"execution_id": 1, "testcase_id": 1, "verdict": 1}).limit(200).to_list(200) if ids else []
        records = []
        for row in page:
            cases = {item["testcase_id"] for item in row["manifest"]["cases"]}
            if row["manifest"].get("mode") == "automated":
                from app.services.automated_executions import summarize
                counts, count = summarize(row)
                records.append({"execution_id": row["execution_id"], "title": row["manifest"]["title"],
                    "release_cycle": row["manifest"]["release_cycle"], "mode": "automated", "case_count": len(cases),
                    "completed_count": count, "result_counts": counts, "lifecycle": row["lifecycle"], "created_at": row["created_at"]})
                continue
            outcomes = {item["testcase_id"]: item["verdict"] for item in results
                        if item["execution_id"] == row["execution_id"] and item["testcase_id"] in cases}
            counts = {verdict: sum(value == verdict for value in outcomes.values())
                      for verdict in ("passed", "failed", "blocked", "needs_review", "cancelled")}
            counts["not_run"] = len(cases) - len(outcomes)
            count = len(outcomes)
            records.append({"execution_id": row["execution_id"], "title": row["manifest"]["title"],
                            "release_cycle": row["manifest"]["release_cycle"], "mode": "manual",
                            "case_count": len(cases), "completed_count": count, "result_counts": counts,
                            "lifecycle": "completed" if count == len(cases) else "in_progress" if count else "not_started",
                            "created_at": row["created_at"]})
        return {"records": records, "has_more": len(rows) > 20}

    async def record_manual(self, project, case, actor, payload, *, actor_name=None):
        await self.case_exists(project, case)
        # _id makes duplicate submission safe even after source changes or a lost response.
        key = digest(["manual-execution-case-v1", project, payload.execution_id, case]) if payload.execution_id else digest(["manual-result-v1", project, case, actor, payload.idempotency_key])
        excluded = {"idempotency_key"} if payload.execution_id else set()
        if payload.step_results is None:
            excluded.add("step_results")
        fingerprint = digest(payload.model_dump(exclude=excluded))
        existing = await self.db["test_results"].find_one({"_id": key, "project_id": project, "testcase_id": case})
        if existing:
            if existing["request_digest"] != fingerprint: raise HTTPException(409, "This save key was used with different content.")
            return self.public(existing)
        execution = None
        if payload.execution_id:
            execution = await self.execution(project, payload.execution_id)
            if execution["manifest"].get("mode") == "automated":
                raise HTTPException(409, "This execution records browser results only.")
            pinned = next((item for item in execution["manifest"]["cases"] if item["testcase_id"] == case), None)
            if not pinned or pinned["specification"]["version_id"] != payload.version_id: raise HTTPException(409, "This case/version is not in the selected execution.")
            spec = pinned["specification"]
            version = {"version_id": spec["version_id"], "case": spec["case"]}
        else:
            version, reason = await self.eligible(project, case)
            if not version or version["version_id"] != payload.version_id:
                raise HTTPException(409, reason or "The approved version changed. Reload and review before recording a new result.")
            spec = self.specification(version)
        actual = payload.actual_result.strip()
        if not actual: raise HTTPException(422, "Describe the actual result without credentials or personal data.")
        required = {item["id"] for item in expectations(version["case"])}
        verified = set(payload.verified_expectation_ids)
        if len(verified) != len(payload.verified_expectation_ids) or not verified.issubset(required):
            raise HTTPException(422, "Select only the approved expectations, once each.")
        if payload.step_results is not None:
            validate_step_results(payload.step_results, version["case"], payload.verdict,
                                  {key for key in verified if key.startswith("step:")})
        if payload.verdict == "passed" and (not required or verified != required):
            raise HTTPException(422, "Confirm every approved expectation before reporting Passed.")
        environment = execution["manifest"]["environment"] if execution else await self.environment(project, payload.environment_id)
        if execution and payload.environment_id and (environment or {}).get("env_id") != payload.environment_id:
            raise HTTPException(409, "The execution environment is pinned and cannot be replaced.")
        result = TestResult(run_id=uuid4().hex, execution_id=payload.execution_id, project_id=project, testcase_id=case, mode="manual", adapter="human-report-v1",
            lifecycle="cancelled" if payload.verdict == "cancelled" else "completed", verdict=payload.verdict, actual_result=actual,
            verified_expectation_ids=payload.verified_expectation_ids, step_results=payload.step_results,
            specification=spec, environment=environment, executor_id=actor, executor_display_name=actor_name[:240] if actor_name else None,
            recorded_at=datetime.now(timezone.utc).isoformat()).model_dump(
                exclude={"step_results"} if payload.step_results is None else set())
        if execution:
            from pymongo import ReturnDocument
            locked = await self.db["manual_test_executions"].find_one_and_update(
                {"project_id": project, "execution_id": payload.execution_id, "manifest.mode": "manual",
                 "manifest_digest": execution["manifest_digest"]},
                {"$set": {"mode_locked": True}}, return_document=ReturnDocument.AFTER)
            if not locked:
                raise HTTPException(409, "The execution mode changed. Refresh before recording results.")
        try:
            await self.db["test_results"].insert_one({"_id": key, "request_digest": fingerprint, **result})
        except DuplicateKeyError:
            existing = await self.db["test_results"].find_one({"_id": key, "project_id": project, "testcase_id": case})
            if not existing or existing["request_digest"] != fingerprint:
                raise HTTPException(409, "Result save conflicted. Reload before saving again.") from None
            return self.public(existing)
        return result
