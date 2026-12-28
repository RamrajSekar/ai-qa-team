"""Manual result/execution API checks with auth/Mongo doubles. No model/browser/network calls."""
import asyncio
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import httpx
from fastapi import FastAPI, HTTPException
import test_test_design_review as design_fixture
from app.config import settings
from app.routes import test_design_routes, test_result_routes as routes, testcase_routes
from app.services.test_results import TestResults, validate_step_results
from app.workers.project_execution_worker import ActionLibraryUnavailable, ProjectExecutionWorker, private_payload
from app.workers.orangehrm_automation_worker import OrangeHRMWorker

class Cursor:
    def __init__(self, rows): self.rows=deepcopy(rows)
    def sort(self, fields, direction=None):
        for key, order in reversed(fields if isinstance(fields,list) else [(fields,direction)]): self.rows.sort(key=lambda row:row.get(key,''),reverse=order==-1)
        return self
    def skip(self,n): self.rows=self.rows[n:]; return self
    def limit(self,n): self.rows=self.rows[:n]; return self
    async def to_list(self,n): return deepcopy(self.rows[:n])
    async def __aiter__(self):
        for row in deepcopy(self.rows):
            yield row
class Collection(design_fixture.Collection):
    @staticmethod
    def matches(doc,query):
        for key, expected in query.items():
            actual = doc
            for part in key.split("."):
                actual = actual.get(part) if isinstance(actual, dict) else None
            if isinstance(expected, dict) and "$in" in expected:
                if actual not in expected["$in"]:
                    return False
            elif isinstance(expected, dict) and "$ne" in expected:
                if actual == expected["$ne"]:
                    return False
            elif actual != expected:
                return False
        return True

    async def update_one(self, query, update, *, upsert=False):
        if "$push" not in update:
            return await super().update_one(query, update, upsert=upsert)
        row = next((item for item in self.docs if self.matches(item, query)), None)
        if row is None:
            return SimpleNamespace(matched_count=0)
        row.update(deepcopy(update["$set"]))
        for key, operation in update["$push"].items():
            row[key] = [*row.get(key, []), *operation["$each"]][operation["$slice"]:]
        return SimpleNamespace(matched_count=1)
    @staticmethod
    def project(doc,projection):
        if projection and not any(projection.values()):
            return {key: value for key, value in doc.items() if key not in projection}
        return {key:value for key,value in doc.items() if projection is None or key=='_id' or projection.get(key) or any(field.startswith(key+".") for field in projection)}
    def find(self,query,projection=None): return Cursor([self.project(row,projection) for row in self.docs if self.matches(row,query)])
    async def find_one(self,query,projection=None,*,sort=None):
        result=await super().find_one(query,sort=sort)
        return self.project(result,projection) if result else None
    def aggregate(self,pipeline):
        self.last_pipeline=deepcopy(pipeline)
        rows=[row for row in self.docs if self.matches(row,pipeline[0]['$match'])]
        rows.sort(key=lambda row:(row['recorded_at'],row['_id']),reverse=True)
        groups={}
        for row in rows: groups.setdefault((row['testcase_id'],row['mode']),{'latest':row})
        return Cursor(list(groups.values()))

class ManualResultTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fixture=design_fixture.TestDesignReviewTests();fixture.addCleanup=self.addCleanup;fixture.addAsyncCleanup=self.addAsyncCleanup;await fixture.asyncSetUp()
        self.version=await fixture.approve(await fixture.draft())
        self.db={name:Collection(*collection.docs) for name,collection in fixture.db.items()}
        self.db['test_results']=Collection();self.db['manual_test_executions']=Collection()
        self.db['environments']=Collection({'_id':'env','project_id':'P1','env_id':'E1','name':'Synthetic','credentials':[{'password':'PRIVATE_CANARY'}]})
        self.user={'_id':'tester','email':'fixture@example.test','name':'Fixture Tester'}
        async def member(project,user):
            if project!='P1': raise HTTPException(404,'Access denied')
        for target,name,value in ((routes,'db',self.db),(routes,'require_project_member',member),(settings.features,'manual_test_results',True)):
            patcher=patch.object(target,name,value);patcher.start();self.addCleanup(patcher.stop)
        app=FastAPI();app.include_router(routes.router);app.dependency_overrides[routes.get_current_user]=lambda:self.user
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test');self.addAsyncCleanup(self.client.aclose)
        self.base='/projects/P1/test-results';self.payload={'version_id':self.version['version_id'],'idempotency_key':'a'*32,'actual_result':'Draft saved appeared','verdict':'passed','verified_expectation_ids':['step:0','assertion:0'],'environment_id':'E1'}
    async def record(self,**fields): return await self.client.post(self.base+'/cases/TC1',json={**self.payload,**fields})
    async def create_execution(self,**fields):
        return await self.client.post(self.base+'/executions',json={'title':'Release checks','release_cycle':'Release 2 / Cycle A','cases':[{'testcase_id':'TC1','version_id':self.version['version_id']}],'idempotency_key':'e'*32,**fields})

    async def test_archive_hides_case_from_picker_and_preserves_pinned_execution(self):
        case = self.db["testcases"].docs[0]
        case.update(title="Save", description="", steps=[], code="", status="approved", created_by=self.user["email"])
        review = test_design_routes.TestDesignReview(self.db)
        draft = test_design_routes.TestDesignDraft(
            case={**self.version["case"], "public_data": []}, idempotency_key="b" * 32,
        )
        replacement = await review.create("P1", "TC1", self.user["_id"], draft)
        self.version = await review.approve("P1", "TC1", self.user["_id"], replacement["version_id"])
        self.payload["version_id"] = self.version["version_id"]
        pinned = await self.create_execution()
        self.assertEqual(pinned.status_code, 201, pinned.text)
        history = deepcopy(self.db["test_design_documents"].docs)
        membership = AsyncMock(return_value=({}, {"role": "TESTER"}))
        with patch.object(testcase_routes, "db", self.db), patch.object(testcase_routes, "require_project_member", membership):
            self.assertEqual(len(await testcase_routes.project_testcases("P1", skip=0, limit=50, current_user=self.user)), 1)
            for _ in range(2):
                await testcase_routes.archive_catalog_testcase("TC1", "P1", self.user)
            self.assertEqual(await testcase_routes.project_testcases("P1", skip=0, limit=50, current_user=self.user), [])
            archived = await testcase_routes.project_testcases("P1", skip=0, limit=50, archived=True, current_user=self.user)
            self.assertEqual([row.testcase_id for row in archived], ["TC1"])
            self.assertEqual(await testcase_routes.list_testcases(project_id="P1", scenario_id=None, current_user=self.user), [])
        self.assertEqual(history, self.db["test_design_documents"].docs)
        state = await review.state("P1", "TC1")
        self.assertTrue(state["archived"])
        self.assertFalse(state["review_required"])
        self.assertEqual(self.version["version_id"], state["active_version_id"])
        blocked = await self.create_execution(idempotency_key="f" * 32)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertIn("archived", blocked.json()["detail"]["cases"][0]["issues"][0])
        recorded = await self.record(execution_id=pinned.json()["execution_id"], environment_id=None)
        self.assertEqual(recorded.status_code, 201, recorded.text)

    async def test_draft_readiness_uses_saved_environment_without_saving_design(self):
        self.db["environments"].docs[0]["base_url"] = "https://qa.example.com/login"
        case = {**self.version["case"], "public_data": [], "procedure": [
            {"instruction": 'Click "Search"', "expected": 'In table "Users", there are 3 visible data rows'},
        ], "assertions": [], "cleanup": []}
        request = test_design_routes.DraftReadiness(case=case, environment_id="E1")
        before = deepcopy(self.db["test_design_documents"].docs)
        with (patch.object(test_design_routes, "db", self.db),
              patch.object(test_design_routes, "require_project_admin", AsyncMock()),
              patch.object(settings.features, "project_automation", True),
              patch.object(settings.features, "project_action_library", True),
              patch.object(settings, "app_env", "test")):
            self.assertEqual(await test_design_routes.draft_readiness("P1", "TC1", request, self.user), {"issues": []})
            request.case.cleanup = ["Remove saved record"]
            result = await test_design_routes.draft_readiness("P1", "TC1", request, self.user)
            self.assertIn("cleanup", result["issues"][0])
        self.assertEqual(before, self.db["test_design_documents"].docs)
        self.assertEqual(self.db["manual_test_executions"].docs, [])

    async def test_close_browser_requests_cleanup_only_for_a_held_project_window(self):
        execution_id = "a" * 32
        method = AsyncMock(return_value=SimpleNamespace(matched_count=1))
        with (patch.object(routes, "require_project_admin", routes.require_project_member),
              patch.object(settings.features, "project_automation", True),
              patch.object(settings, "app_env", "test"),
              patch.object(self.db["manual_test_executions"], "update_one", method)):
            response = await self.client.post(self.base + f"/executions/{execution_id}/close-browser")
            self.assertEqual(response.status_code, 204, response.text)
        query, update = method.await_args.args
        self.assertEqual(query["project_id"], "P1")
        self.assertEqual(query["manifest.browser"], "local")
        self.assertTrue(query["manifest.environment.headed"])
        self.assertIn("$gt", query["browser_hold.closes_at"])
        self.assertEqual(update, {"$set": {"browser_hold.close_requested": True}})

    async def test_held_runner_receives_close_without_losing_step_results(self):
        # This child uses the same private pipe as the browser process. It models
        # a held window waiting for the parent to request cleanup.
        script = ("import json, os, sys\n"
                  "json.loads(sys.stdin.buffer.readline())\n"
                  "print('{\"event\":\"browser_open\"}', flush=True)\n"
                  "assert os.read(sys.stdin.fileno(), 1) == b''\n"
                  "print('{\"event\":\"result\",\"checks\":{\"step:0\":\"passed\"},\"cleanup\":true}', flush=True)\n")
        browser_opened = AsyncMock()

        async def close_requested():
            return browser_opened.await_count == 1

        with TemporaryDirectory() as tmp, patch.object(settings, "visual_runner_python", sys.executable):
            runner = Path(tmp) / "fixture.py"
            runner.write_text(script, encoding="utf-8")
            async with asyncio.timeout(5):
                checks, cleanup = await OrangeHRMWorker.execute(
                    {"browser": "local"}, close_requested, AsyncMock(), runner=runner,
                    check_keys={"step:0"}, browser_opened=browser_opened)
        browser_opened.assert_awaited_once()
        self.assertEqual(checks, {"step:0": "passed"})
        self.assertTrue(cleanup)

    async def test_clone_completed_manual_execution_resets_results_and_is_idempotent(self):
        created = await self.create_execution(environment_id="E1")
        source_id = created.json()["execution_id"]
        await self.record(execution_id=source_id, environment_id=None)
        path = self.base + "/executions/" + source_id
        original = (await self.client.get(path)).json()
        self.assertEqual(original["lifecycle"], "completed")

        request = {"title": "Repeat release checks", "release_cycle": "Cycle B", "idempotency_key": "d" * 32}
        response = await self.client.post(path + "/clone", json=request)
        self.assertEqual(response.status_code, 201, response.text)
        clone_id = response.json()["execution_id"]
        self.assertNotEqual(clone_id, source_id)
        clone = (await self.client.get(self.base + "/executions/" + clone_id)).json()
        self.assertEqual(clone["manifest"]["title"], request["title"])
        self.assertEqual(clone["manifest"]["release_cycle"], "Cycle B")
        self.assertEqual(clone["manifest"]["environment"], original["manifest"]["environment"])
        self.assertEqual(clone["manifest"]["cases"], original["manifest"]["cases"])
        self.assertEqual(clone["lifecycle"], "not_started")
        self.assertEqual(clone["results"], [])
        self.assertEqual((await self.client.get(path)).json(), original)
        self.assertEqual((await self.client.post(path + "/clone", json=request)).json(), response.json())
        self.assertEqual((await self.client.post(path + "/clone", json={**request, "title": "Other"})).status_code, 409)
        other_project = await self.client.post(path.replace("/P1/", "/P2/") + "/clone", json=request)
        self.assertEqual(other_project.status_code, 404)

    async def test_cloning_automated_execution_requires_admin_and_does_not_copy_a_job(self):
        self.db["environments"].docs[0].update(base_url="https://qa.example.com/login", revision=2)
        version = {"version_id": self.version["version_id"], "content_digest": "approved-digest", "case": {
            "title": "Open the login form",
            "procedure": [{"instruction": "Open the environment URL", "expected": "The login form is visible"}],
        }}
        request = {"title": "Release check", "release_cycle": "Cycle 1", "environment_id": "E1", "browser": "local",
                   "idempotency_key": "b" * 32, "cases": [{"testcase_id": "TC1", "version_id": version["version_id"]}]}

        async def project_admin(project, user):
            return {}, {"role": "ADMIN"}

        with (patch.object(routes, "require_project_admin", new=project_admin),
              patch.object(settings.features, "project_automation", True),
              patch.object(settings, "app_env", "test"),
              patch.object(TestResults, "eligible", return_value=(version, None))):
            created = await self.client.post(self.base + "/executions/automated", json=request)
            self.assertEqual(created.status_code, 201, created.text)
            source = self.db["manual_test_executions"].docs[0]
            source.update(lifecycle="completed", case_runs=[{"verdict": "passed", "checks": {"step:0": "passed"}}],
                          github_run_id="123", execution_token="used-token", dispatch_requested_by="tester", mode_locked=True)
            path = self.base + "/executions/" + source["execution_id"] + "/clone"
            clone_request = {"title": "Repeat automated check", "release_cycle": "Cycle 2", "idempotency_key": "d" * 32}
            self.assertEqual((await self.client.post(path, json=clone_request)).status_code, 403)
            with patch.object(routes, "require_project_member", new=project_admin):
                response = await self.client.post(path, json=clone_request)
                self.assertEqual(response.status_code, 201, response.text)
                clone = self.db["manual_test_executions"].docs[-1]
                self.assertEqual(clone["lifecycle"], "not_started")
                self.assertEqual(clone["manifest"]["browser"], "local")
                self.assertEqual(clone["case_runs"], [{"verdict": None, "checks": {}}])
                for field in ("github_run_id", "execution_token", "dispatch_requested_by", "mode_locked"):
                    self.assertNotIn(field, clone)
                self.assertEqual(source["case_runs"][0]["verdict"], "passed")

    async def test_saved_execution_can_change_mode_until_it_starts(self):
        await self.create_execution()
        execution = self.db["manual_test_executions"].docs[0]
        path = self.base + "/executions/" + execution["execution_id"]
        self.db["manual_test_snapshots"] = Collection()
        self.db["environments"].docs[0].update(base_url="https://qa.example.com/login", revision=2)
        version = {"version_id": self.version["version_id"], "content_digest": "approved-digest", "case": {
            "title": "Open the login form",
            "procedure": [{"instruction": "Open the environment URL", "expected": "The login form is visible"}],
        }}
        with (patch.object(routes, "require_project_admin", routes.require_project_member),
              patch.object(settings.features, "project_automation", True),
              patch.object(settings, "app_env", "test"),
              patch.object(settings, "visual_runner_python", "python"),
              patch.object(settings, "visual_runner_chrome", "chrome"),
              patch.object(settings, "visual_runner_driver", "driver"),
              patch.object(TestResults, "eligible", return_value=(version, None))):
            select = {"mode": "automated", "environment_id": "E1", "browser": "local"}
            changed = await self.client.patch(path + "/mode", json=select)
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertEqual(changed.json()["execution_id"], execution["execution_id"])
            detail = (await self.client.get(path)).json()
            self.assertEqual(detail["manifest"]["environment"]["base_url"], "https://qa.example.com/login")
            self.assertNotIn("credentials", detail["manifest"]["environment"])
            self.assertEqual(detail["manifest"]["mode"], "automated")
            self.assertEqual((await self.record(execution_id=execution["execution_id"])).status_code, 409)
            self.assertEqual((await self.client.patch(path + "/mode", json={"mode": "manual"})).status_code, 200)
            self.assertEqual((await self.client.get(path)).json()["manifest"]["mode"], "manual")
            self.assertEqual((await self.client.patch(path + "/mode", json=select)).status_code, 200)
            stale = await self.client.post(path + "/start", json={"manifest_digest": "0" * 64})
            self.assertEqual(stale.status_code, 409)
            started = await self.client.post(path + "/start", json={"manifest_digest": execution["manifest_digest"]})
            self.assertEqual(started.json()["lifecycle"], "queued")
            self.assertEqual((await self.client.patch(path + "/mode", json={"mode": "manual"})).status_code, 409)
            self.assertEqual(len(self.db["manual_test_executions"].docs), 1)

    async def test_manual_result_locks_mode(self):
        created = await self.create_execution()
        execution_id = created.json()["execution_id"]
        self.assertEqual((await self.record(execution_id=execution_id, environment_id=None)).status_code, 201)
        self.assertTrue(self.db["manual_test_executions"].docs[0]["mode_locked"])

    async def test_manual_creation_identifies_the_stale_case_without_creating_a_partial_execution(self):
        selected = [{"testcase_id": "TC1", "version_id": self.version["version_id"]},
                    {"testcase_id": "TC2", "version_id": "2" * 32}]

        async def eligible(project, testcase):
            return ((self.version, None) if testcase == "TC1"
                    else (None, "Review and approve the source scenario before test design approval."))

        with patch.object(TestResults, "eligible", side_effect=eligible):
            rejected = await self.create_execution(cases=selected)
            self.assertEqual(rejected.status_code, 409)
            cases = rejected.json()["detail"]["cases"]
            self.assertEqual(cases[0], {**selected[0], "issues": []})
            self.assertEqual(cases[1]["testcase_id"], "TC2")
            self.assertIn("source scenario", cases[1]["issues"][0])
            self.assertEqual(self.db["manual_test_executions"].docs, [])
            self.assertEqual((await self.create_execution(cases=selected[:1])).status_code, 201)

    async def test_production_api_can_queue_local_without_local_binaries(self):
        self.db["environments"].docs[0].update(base_url="https://qa.example.com/login", revision=2,
                                              default_headed=True, capture_failure_snapshot=True,
                                              keep_browser_open_after_run=True)
        version = {"version_id": self.version["version_id"], "content_digest": "approved-digest", "case": {
            "title": "Open the login form",
            "procedure": [{"instruction": "Open the environment URL", "expected": "The login form is visible"}],
        }}
        with (patch.object(routes, "require_project_admin", routes.require_project_member),
              patch.object(settings, "app_env", "production"), patch.object(settings.features, "project_automation", False),
              patch.object(settings, "visual_runner_python", None), patch.object(settings, "visual_runner_chrome", None),
              patch.object(settings, "visual_runner_driver", None),
              patch.object(settings, "project_automation_browserstack_enabled", False),
              patch.object(TestResults, "eligible", return_value=(version, None))):
            environments = self.base + "/automation-environments"
            self.assertEqual((await self.client.get(environments)).status_code, 403)
            settings.features.project_automation = True
            self.assertEqual((await self.client.get(environments)).json()[0]["browsers"], ["local"])
            self.assertTrue((await self.client.get(environments)).json()[0]["default_headed"])
            request = {"title": "Release check", "release_cycle": "Cycle 1", "environment_id": "E1",
                       "browser": "local", "idempotency_key": "b" * 32,
                       "cases": [{"testcase_id": "TC1", "version_id": version["version_id"]}]}
            preview = {key: request[key] for key in ("environment_id", "browser", "cases")}
            readiness = self.base + "/automation-readiness"
            version["case"]["assertions"] = ["Check the visual styling"]
            review = await self.client.post(readiness, json=preview)
            self.assertEqual(review.json()["cases"][0]["issues"], ["Additional expectation 1: check is unsupported."])
            rejected = await self.client.post(self.base + "/executions/automated", json={**request, "require_ready": True})
            self.assertEqual(rejected.status_code, 409)
            self.assertEqual(self.db["manual_test_executions"].docs, [])
            del version["case"]["assertions"]
            ready = await self.client.post(readiness, json=preview)
            self.assertEqual(ready.json(), {"cases": [{**preview["cases"][0], "issues": []}]})
            self.assertEqual(ready.headers["cache-control"], "private, no-store")
            created = await self.client.post(self.base + "/executions/automated", json=request)
            self.assertEqual(created.status_code, 201, created.text)
            execution = self.base + "/executions/" + created.json()["execution_id"]
            detail = (await self.client.get(execution)).json()
            self.assertTrue(detail["manifest"]["environment"]["headed"])
            self.assertTrue(detail["manifest"]["environment"]["capture_failure_snapshot"])
            self.assertTrue(detail["manifest"]["environment"]["keep_browser_open_after_run"])
            row = self.db["manual_test_executions"].docs[0]
            with (patch("app.workers.project_execution_worker.authorize"),
                  patch("app.workers.project_execution_worker.worker_browser_configured", return_value=True)):
                worker_input = await private_payload(self.db, row, row["manifest"]["cases"][0])
                self.assertTrue(worker_input["headed"])
                self.assertTrue(worker_input["capture_failure_snapshot"])
                self.assertEqual(worker_input["keep_browser_open_seconds"], 60)
            result = await self.client.post(execution + "/start", json={"manifest_digest": detail["manifest_digest"]})
            self.assertEqual(result.status_code, 202, result.text)
            self.assertEqual(result.json()["lifecycle"], "queued")
            self.db["manual_test_executions"].docs[0]["case_runs"][0]["automatic_snapshot"] = {"data": b"PRIVATE_PIXEL_CANARY"}
            result = await self.client.get(execution)
            self.assertEqual(result.status_code, 200)
            self.assertNotIn("PRIVATE_PIXEL_CANARY", result.text)
            self.assertTrue(result.json()["case_runs"][0]["automatic_snapshot_available"])

    async def test_local_dropdown_execution_requires_the_action_library_on_the_worker(self):
        self.db["environments"].docs[0].update(base_url="https://qa.example.com/users", revision=1)
        version = {"version_id": self.version["version_id"], "content_digest": "approved-digest", "case": {
            "title": "Filter by User Role",
            "procedure": [{
                "instruction": 'Choose "ESS" from dropdown "User Role"',
                "expected": 'Option "ESS" is selected in dropdown "User Role"',
            }],
        }}
        request = {"title": "Local dropdown check", "release_cycle": "Cycle 1", "environment_id": "E1",
                   "browser": "local", "idempotency_key": "d" * 32, "require_ready": True,
                   "cases": [{"testcase_id": "TC1", "version_id": version["version_id"]}]}
        with (patch.object(routes, "require_project_admin", routes.require_project_member),
              patch.object(settings.features, "project_automation", True),
              patch.object(settings.features, "project_action_library", True),
              patch.object(TestResults, "eligible", return_value=(version, None)),
              patch("app.workers.project_execution_worker.authorize"),
              patch("app.workers.project_execution_worker.worker_browser_configured", return_value=True)):
            created = await self.client.post(self.base + "/executions/automated", json=request)
            self.assertEqual(created.status_code, 201, created.text)
            row = self.db["manual_test_executions"].docs[0]
            pinned_case = row["manifest"]["cases"][0]
            with patch.object(settings.features, "project_action_library", False):
                with self.assertRaises(ActionLibraryUnavailable):
                    await private_payload(self.db, row, pinned_case)
            payload = await private_payload(self.db, row, pinned_case)
            self.assertEqual(payload["plan"], pinned_case["plan"])
            self.assertEqual(payload["plan"]["steps"][0]["action"]["kind"], "choose_dropdown_option")
            self.assertEqual(payload["plan"]["steps"][0]["check"]["kind"], "dropdown_option_selected")

    async def test_local_worker_logs_action_results_without_case_content_or_credentials(self):
        from app.services.automated_executions import EXECUTIONS, utcnow

        row = {"_id": "record", "project_id": "P1", "execution_id": "a" * 32,
               "manifest": {"cases": [{"testcase_id": "TC1"}]}, "case_runs": [{"verdict": None}]}
        plan = {"steps": [{"action": {"kind": "sign_in", "value": "PRIVATE_CASE_TEXT"}},
                          {"action": {"kind": "click"}}], "assertions": []}
        rows = SimpleNamespace(find_one_and_update=AsyncMock(return_value=row),
                               update_one=AsyncMock(side_effect=[SimpleNamespace(matched_count=1),
                                                               SimpleNamespace(matched_count=0)]))
        slots = SimpleNamespace(delete_one=AsyncMock(), insert_one=AsyncMock(),
                                update_one=AsyncMock(return_value=SimpleNamespace(matched_count=1)),
                                find_one=AsyncMock(return_value=True))
        rows.find_one = AsyncMock(return_value=row)
        worker = ProjectExecutionWorker({EXECUTIONS: rows, "approved_visual_execution_slots": slots})
        with (patch("app.workers.project_execution_worker.private_payload", return_value={
                  "plan": plan, "credentials": {"password": "PRIVATE_PASSWORD"}}),
              patch("app.workers.project_execution_worker.require_available"),
              patch.object(OrangeHRMWorker, "execute", return_value=({"step:0": "failed", "step:1": "not_run"}, True)),
              self.assertLogs("app.workers.project_execution_worker", level="INFO") as log):
            self.assertTrue(await worker.run_case(row, "local-slot", utcnow()))
        transcript = "\n".join(log.output)
        self.assertIn("TC1 | step 1 sign_in | failed", transcript)
        self.assertIn("TC1 | step 2 click | not_run", transcript)
        self.assertNotIn("PRIVATE_", transcript)

    async def test_browserstack_uses_the_saved_host_without_an_environment_proxy_mapping(self):
        self.db["environments"].docs[0].update(base_url="https://other.example.com/login", revision=1)
        version = {"version_id": self.version["version_id"], "content_digest": "approved-digest", "case": {
            "title": "Open login", "procedure": [{"instruction": "Open the environment URL", "expected": "Login form is visible"}],
        }}
        request = {"title": "Hosted check", "release_cycle": "Cycle 1", "environment_id": "E1",
                   "browser": "browserstack", "idempotency_key": "c" * 32,
                   "cases": [{"testcase_id": "TC1", "version_id": version["version_id"]}]}
        with (patch.object(routes, "require_project_admin", routes.require_project_member),
              patch.object(settings.features, "project_automation", True),
              patch.object(settings, "project_automation_browserstack_enabled", False),
              patch.object(settings, "browserstack_local_binary", "managed-tunnel"),
              patch.object(TestResults, "eligible", return_value=(version, None))):
            environments = self.base + "/automation-environments"
            self.assertEqual((await self.client.get(environments)).json()[0]["browsers"], ["local"])
            self.assertEqual((await self.client.post(self.base + "/executions/automated", json=request)).status_code, 409)
            settings.project_automation_browserstack_enabled = True
            self.assertEqual((await self.client.get(environments)).json()[0]["browsers"], ["local", "browserstack"])
            created = await self.client.post(self.base + "/executions/automated", json=request)
            self.assertEqual(created.status_code, 201, created.text)
            row = self.db["manual_test_executions"].docs[0]
            with (patch("app.workers.project_execution_worker.authorize"),
                  patch("app.workers.project_execution_worker.worker_browser_configured", return_value=True)):
                payload = await private_payload(self.db, row, row["manifest"]["cases"][0])
            self.assertEqual(payload["host"], "other.example.com")
            self.assertEqual(payload["provider"]["tunnel_binary"], "managed-tunnel")
            self.assertNotIn("proxy", payload["provider"])
    async def test_results_are_append_only_and_do_not_edit_specification(self):
        before=deepcopy(self.db['test_design_documents'].docs)
        self.assertEqual((await self.record()).status_code,201)
        self.assertEqual((await self.record(idempotency_key='b'*32,verdict='failed',actual_result='Confirmation absent')).status_code,201)
        history=await self.client.get(self.base+'/cases/TC1');self.assertEqual(len(history.json()['records']),2);self.assertEqual(history.headers['cache-control'],'private, no-store')
        self.assertEqual(before,self.db['test_design_documents'].docs)
        self.assertNotIn('PRIVATE_CANARY',history.text)
    async def test_pass_requires_every_expected_result_and_rejects_untrusted_fields(self):
        self.assertEqual((await self.record(verified_expectation_ids=['step:0'])).status_code,422)
        self.assertEqual((await self.record(verified_expectation_ids=['invented'])).status_code,422)
        response=await self.record(mode='automated',secret='INPUT_CANARY');self.assertEqual(response.status_code,422);self.assertNotIn('INPUT_CANARY',response.text)
        self.assertEqual((await self.record(actual_result='   ')).status_code,422)
        self.assertEqual(self.db['test_results'].docs,[])
    async def test_step_results_are_validated_and_saved_against_the_pinned_procedure(self):
        self.assertEqual((await self.record(step_results=['passed', 'failed'])).status_code,422)
        self.assertEqual((await self.record(step_results=['blocked'], verdict='failed', verified_expectation_ids=[])).status_code,422)
        self.assertEqual((await self.record(step_results=['not_run'], verdict='passed', verified_expectation_ids=[])).status_code,422)
        self.assertEqual((await self.record(step_results=['passed'], verified_expectation_ids=['step:0'])).status_code,422)
        payload = {'step_results':['blocked'], 'verdict':'blocked', 'verified_expectation_ids':[]}
        saved = await self.record(**payload)
        self.assertEqual(saved.status_code,201,saved.text)
        self.assertEqual(saved.json()['step_results'],['blocked'])
        self.assertEqual((await self.record(**payload)).json(),saved.json())
        history=(await self.client.get(self.base+'/cases/TC1')).json()['records']
        self.assertEqual(history[0]['verdict'],'blocked')
        self.assertEqual(history[0]['step_results'],['blocked'])

    def test_blocked_takes_precedence_over_failed_with_steps_not_run(self):
        case={"procedure":[{"expected":"One"},{"expected":"Two"},{"expected":"Three"}]}
        validate_step_results(["failed","blocked","not_run"],case,"blocked",set())
        validate_step_results(["passed","failed","not_run"],case,"failed",{"step:0"})
        validate_step_results(["passed","not_run","not_run"],case,"cancelled",{"step:0"})
        with self.assertRaises(HTTPException):
            validate_step_results(["failed","blocked","not_run"],case,"failed",set())
        with self.assertRaises(HTTPException):
            validate_step_results(["failed","blocked","not_run"],case,"blocked",{"step:1"})
    async def test_duplicate_submission_and_conflicting_reuse(self):
        responses=await asyncio.gather(self.record(),self.record());self.assertEqual([r.status_code for r in responses],[201,201]);self.assertEqual(responses[0].json()['run_id'],responses[1].json()['run_id']);self.assertEqual(len(self.db['test_results'].docs),1)
        self.assertEqual((await self.record(actual_result='Different')).status_code,409)
    async def test_stale_approvals_block_new_attempt_but_history_survives(self):
        await self.record();self.db['stories'].docs[0]['title']='Changed'
        self.assertEqual((await self.record(idempotency_key='b'*32)).status_code,409)
        history=(await self.client.get(self.base+'/cases/TC1')).json();self.assertIsNone(history['eligible_version']);self.assertEqual(len(history['records']),1)
        self.assertEqual((await self.record()).status_code,201)
    async def test_project_feature_and_environment_isolation(self):
        self.assertEqual((await self.record(environment_id='FOREIGN')).status_code,404)
        for method,path,body in [('GET','?case_ids=TC1',None),('GET','/cases/TC1',None),('POST','/cases/TC1',self.payload),('GET','/executions',None)]:
            response=await self.client.request(method,'/projects/P2/test-results'+path,json=body);self.assertEqual(response.status_code,404)
        settings.features.manual_test_results=False
        self.assertEqual((await self.record()).status_code,403);self.assertEqual((await self.client.get(self.base+'?case_ids=TC1')).status_code,403)
    async def test_summaries_are_mode_and_project_scoped(self):
        await self.record()
        row=deepcopy(self.db['test_results'].docs[0]);row.update(_id='other',run_id='f'*32,mode='automated',adapter='future-trusted-adapter',verdict='blocked');self.db['test_results'].docs.append(row)
        row=deepcopy(row);row.update(_id='foreign',project_id='P2',verdict='failed');self.db['test_results'].docs.append(row)
        response=await self.client.get(self.base+'?case_ids=TC1');self.assertEqual(response.status_code,200);self.assertEqual(response.json()['TC1']['manual']['verdict'],'passed');self.assertEqual(response.json()['TC1']['automated']['verdict'],'blocked')
        self.assertEqual(self.db['test_results'].last_pipeline[0]['$match']['project_id'],'P1')
    async def test_execution_pins_release_and_versions_and_records_after_source_change(self):
        response=await self.create_execution();self.assertEqual(response.status_code,201,response.text);execution=response.json()['execution_id']
        self.db['stories'].docs[0]['title']='Later source change'
        saved=await self.record(execution_id=execution,environment_id=None,verdict='failed',actual_result='Wrong confirmation');self.assertEqual(saved.status_code,201,saved.text)
        result=await self.client.get(self.base+'/executions/'+execution);self.assertEqual(result.status_code,200);self.assertEqual(result.json()['manifest']['release_cycle'],'Release 2 / Cycle A');self.assertEqual(result.json()['lifecycle'],'completed');self.assertEqual(result.json()['results'][0]['verdict'],'failed')
        self.assertEqual((await self.record(execution_id=execution,idempotency_key='b'*32)).status_code,409)
        self.assertEqual(len(self.db['test_results'].docs),1)
    async def test_execution_creation_idempotence_stale_selection_and_access(self):
        a,b=await asyncio.gather(self.create_execution(),self.create_execution());self.assertEqual(a.json(),b.json());self.assertEqual(len(self.db['manual_test_executions'].docs),1)
        self.assertEqual((await self.client.get('/projects/P2/test-results/executions/'+a.json()['execution_id'])).status_code,404)
        self.assertEqual((await self.create_execution(release_cycle='Changed')).status_code,409)
        self.assertEqual((await self.create_execution(cases=[{'testcase_id':'TC1','version_id':'f'*32}],idempotency_key='d'*32)).status_code,409)
        self.assertEqual((await self.create_execution(cases=[{'testcase_id':'TC1','version_id':self.version['version_id']}]*2,idempotency_key='c'*32)).status_code,422)
    async def test_historical_pagination_and_cancelled_verdict(self):
        for i in range(22):
            response=await self.record(idempotency_key=f'{i:032x}',verdict='cancelled',actual_result='Stopped by tester');self.assertEqual(response.status_code,201)
        first=(await self.client.get(self.base+'/cases/TC1')).json();second=(await self.client.get(self.base+'/cases/TC1?skip=20')).json();self.assertTrue(first['has_more']);self.assertEqual(len(first['records']),20);self.assertEqual(len(second['records']),2);self.assertEqual(first['records'][0]['lifecycle'],'cancelled')

    async def test_unauthenticated_requests_reject_before_database_writes(self):
        self.client._transport.app.dependency_overrides.clear()
        self.assertEqual((await self.client.get(self.base+'?case_ids=TC1')).status_code,401)
        self.assertEqual((await self.record()).status_code,401)
        self.assertEqual(self.db['test_results'].docs,[])

    async def test_manual_review_of_legacy_case_without_knowledge_does_not_bypass_linked_case(self):
        from app.services.test_design_review import TestDesignReview
        from app.models.test_design_review import TestDesignDraft
        settings.features.product_knowledge=False;settings.features.story_analysis=False
        review=TestDesignReview(self.db)
        state=await review.state('P1','TC1');self.assertTrue(state['review_required']);self.assertIn('cannot bypass',state['context_error'])
        for collection in ('testcases','scenarios'):
            self.db[collection].docs[0].pop('knowledge_version_id',None)
        self.db['test_design_documents'].docs=[]
        content=deepcopy(self.version['case']);content['public_data']=[];content['rule_references']=[]
        draft=await review.create('P1','TC1','reviewer',TestDesignDraft(case=content,idempotency_key='d'*32))
        version=await review.approve('P1','TC1','reviewer',draft['version_id'])
        self.assertEqual(version['context']['design_basis'],'reviewer-authored-expectations-v1');self.assertIsNone(version['context']['knowledge_version_id'])
        response=await self.record(version_id=version['version_id']);self.assertEqual(response.status_code,201,response.text)

    async def test_optional_extra_checks_leave_every_step_required_for_pass(self):
        from app.services.test_design_review import TestDesignReview
        from app.models.test_design_review import TestDesignDraft
        review=TestDesignReview(self.db)
        content=deepcopy(self.version['case']);content['public_data']=[]
        for field in ('assertions','cleanup','acceptance_criteria_refs','rule_references'): content.pop(field,None)
        draft=await review.create('P1','TC1','reviewer',TestDesignDraft(case=content,parent_version_id=self.version['version_id'],idempotency_key='9'*32))
        approved=await review.approve('P1','TC1','reviewer',draft['version_id'])
        rejected=await self.record(version_id=approved['version_id'],verified_expectation_ids=[])
        self.assertEqual(rejected.status_code,422)
        saved=await self.record(version_id=approved['version_id'],verified_expectation_ids=['step:0'])
        self.assertEqual(saved.status_code,201,saved.text)

    async def test_design_status_tracks_current_pending_draft_and_approval(self):
        from app.services.test_design_review import TestDesignReview
        from app.models.test_design_review import TestDesignDraft
        results=TestResults(self.db)
        self.assertEqual((await results.summaries('P1',['TC1']))['TC1']['design_status'],'approved')
        content=deepcopy(self.version['case']);content['public_data']=[]
        review=TestDesignReview(self.db)
        version=await review.create('P1','TC1','reviewer',TestDesignDraft(case=content,parent_version_id=self.version['version_id'],idempotency_key='7'*32))
        self.assertEqual((await results.summaries('P1',['TC1']))['TC1']['design_status'],'in_review')
        await review.approve('P1','TC1','reviewer',version['version_id'])
        self.assertEqual((await results.summaries('P1',['TC1']))['TC1']['design_status'],'approved')

    async def test_executor_identity_comes_from_authenticated_user(self):
        response=await self.record()
        self.assertEqual(response.status_code,201)
        self.assertEqual(response.json()['executor_id'],'tester')
        self.assertEqual(response.json()['executor_display_name'],'Fixture Tester')
        history = (await self.client.get(self.base, params={'case_ids': 'TC1'})).json()['TC1']
        self.assertEqual(history['approved_by_display_name'], self.version['approved_by_display_name'])
        self.assertEqual(history['manual']['executor_display_name'], 'Fixture Tester')
        self.assertEqual(history['manual']['recorded_at'], response.json()['recorded_at'])
        self.user['name']='Renamed Tester'
        again=await self.record()
        self.assertEqual(again.json()['executor_display_name'],'Fixture Tester')
        rejected=await self.record(idempotency_key='0'*32,executor_display_name='Spoof')
        self.assertEqual(rejected.status_code,422)

    async def test_execution_list_counts_are_scoped_and_completion_is_not_pass(self):
        execution = (await self.create_execution()).json()['execution_id']
        before = (await self.client.get(self.base+'/executions')).json()['records'][0]
        self.assertEqual(before['lifecycle'], 'not_started')
        self.assertEqual(before['result_counts']['not_run'], 1)
        await self.record(execution_id=execution, environment_id=None, verdict='failed')
        foreign = deepcopy(self.db['test_results'].docs[0]); foreign.update({'_id':'foreign', 'project_id':'P2', 'verdict':'passed'})
        self.db['test_results'].docs.append(foreign)
        after = (await self.client.get(self.base+'/executions')).json()['records'][0]
        self.assertEqual(after['lifecycle'], 'completed')
        self.assertEqual(after['completed_count'], 1)
        self.assertEqual(after['result_counts'], {'passed':0,'failed':1,'blocked':0,'needs_review':0,'cancelled':0,'not_run':0})
