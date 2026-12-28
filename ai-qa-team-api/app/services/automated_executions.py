"""Project-scoped creation and control of approved browser executions."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, model_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.models.approved_visual_run import Contract
from app.models.test_result import ManualExecutionInput, SelectedCase
from app.services.approved_visual_run import digest
from app.services import browserstack_connections, github_browserstack, project_execution_devices
from app.services.project_browser_plan import POLICY, compile_case, enabled_action_library, require_available, target_host
from app.services.test_results import TestResults


EXECUTIONS = "manual_test_executions"  # Existing execution history and erasure scope.
TERMINAL = {"passed", "failed", "blocked", "needs_review", "cancelled"}
LOCAL_BROWSER_HOLD_SECONDS = 60


class AutomationReadinessInput(Contract):
    cases: list[SelectedCase] = Field(min_length=1, max_length=10)
    environment_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    browser: Literal["local", "browserstack", "device"]
    credential_role: str | None = Field(default=None, min_length=1, max_length=100)


class AutomatedExecutionInput(AutomationReadinessInput, ManualExecutionInput):
    require_ready: bool = False


class ExecutionModeInput(Contract):
    mode: Literal["manual", "automated"]
    environment_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")
    browser: Literal["local", "browserstack", "device"] | None = None
    credential_role: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def require_automated_selection(self):
        if self.mode == "automated" and (not self.environment_id or not self.browser):
            raise ValueError("Choose an environment and browser.")
        return self


class StartExecutionInput(Contract):
    manifest_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


def utcnow():
    return datetime.now(timezone.utc)


def browser_offered(browser, project=None):
    if browser == "local":
        return True
    if browser == "device":
        return settings.project_automation_byo
    if settings.github_browserstack:
        return github_browserstack.configured(project)
    return settings.project_automation_browserstack_enabled


def worker_browser_configured(browser):
    if not settings.visual_runner_python:
        return False
    if browser == "local":
        return bool(settings.visual_runner_chrome and settings.visual_runner_driver)
    return bool(browser_offered(browser) and settings.browserstack_username and settings.browserstack_access_key
                and sys.platform == "win32" and settings.browserstack_local_binary
                and Path(settings.browserstack_local_binary).is_file())


def summarize(row):
    counts = {outcome: 0 for outcome in (*sorted(TERMINAL), "not_run")}
    for case in row["case_runs"]:
        counts[case["verdict"] or "not_run"] += 1
    return counts, len(row["case_runs"]) - counts["not_run"]


class AutomatedExecutions:
    def __init__(self, db):
        self.db = db
        self.rows = db[EXECUTIONS]
        self.design = TestResults(db)

    async def environments(self, project):
        require_available()
        rows = await self.db["environments"].find(
            {"project_id": project}, {"_id": 0, "env_id": 1, "env_type": 1, "name": 1, "base_url": 1, "default_headed": 1,
                                    "keep_browser_open_after_run": 1,
                                    "credentials.role": 1, "credentials.password_configured": 1, "browserstack_connection": 1,
                                    "execution_device.last_seen": 1, "execution_device.expires_at": 1},
        ).limit(100).to_list(100)
        account = await browserstack_connections.project_account(self.db, project) if settings.project_automation_byo else None
        choices = []
        for row in rows:
            try:
                target_host(row.get("base_url", ""))
            except HTTPException:
                continue
            if not row.get("env_id"):
                continue
            connection = row.get("browserstack_connection", "managed")
            browsers = ["local"]
            if browser_offered("browserstack", project) and (connection == "managed" or
                    (github_browserstack.configured(project) and (account or {}).get("browserstack_connection"))):
                browsers.append("browserstack")
            device_online = settings.project_automation_byo and project_execution_devices.online(row.get("execution_device"), utcnow())
            if device_online:
                browsers.append("device")
            choices.append({"env_id": row["env_id"], "name": row.get("name") or row.get("env_type") or row["env_id"],
                "default_headed": row.get("default_headed") is True,
                "keep_browser_open_after_run": row.get("default_headed") is True and row.get("keep_browser_open_after_run") is True,
                "roles": [item["role"] for item in row.get("credentials", []) if item.get("password_configured")],
                "browserstack_connection": connection, "device_online": bool(device_online), "browsers": browsers})
        return choices

    async def create(self, project, actor, payload):
        require_available()
        identity = digest([POLICY, project, actor, payload.idempotency_key])
        fingerprint = digest(payload.model_dump(exclude=set() if payload.require_ready else {"require_ready"}))
        scope = {"_id": identity, "project_id": project}
        existing = await self.rows.find_one(scope)
        if existing:
            return self.match(existing, fingerprint)
        manifest, states = await self.prepare(project, payload)
        if payload.require_ready and any(case["issues"] for case in manifest["cases"]):
            raise HTTPException(409, "Automation readiness changed. Check readiness again before creating the execution.")
        row = {**scope, "execution_id": uuid4().hex, "schema_version": POLICY, "manifest": manifest,
               "manifest_digest": digest([project, manifest], settings.jwt_secret_key.encode()),
               "request_digest": fingerprint, "case_runs": states, "lifecycle": self.initial_state(states),
               "created_by": actor, "created_at": utcnow().isoformat()}
        try:
            await self.rows.insert_one(row)
        except DuplicateKeyError:
            return self.match(await self.rows.find_one(scope), fingerprint)
        return self.match(row, fingerprint)

    @staticmethod
    def initial_state(states):
        return "not_started" if any(state["verdict"] is None for state in states) else "completed"

    async def prepare(self, project, payload):
        if not payload.title.strip() or not payload.release_cycle.strip():
            raise HTTPException(422, "Enter a title and Release/Cycle details.")
        selection, cases = await self.prepare_cases(project, payload)
        manifest = {"title": payload.title.strip(), "release_cycle": payload.release_cycle.strip(), "mode": "automated",
                    "adapter": POLICY, **selection, "cases": cases}
        states = [{"verdict": "needs_review" if case["issues"] else None, "checks": {}} for case in cases]
        return manifest, states

    async def readiness(self, project, payload):
        require_available()
        _, cases = await self.prepare_cases(project, payload)
        return {"cases": [
            {"testcase_id": case["testcase_id"], "version_id": case["specification"]["version_id"], "issues": case["issues"]}
            for case in cases
        ]}

    async def prepare_cases(self, project, payload):
        if len({item.testcase_id for item in payload.cases}) != len(payload.cases):
            raise HTTPException(422, "Select each case once.")
        env = await self.db["environments"].find_one({"project_id": project, "env_id": payload.environment_id},
            {"_id": 0, "env_id": 1, "env_type": 1, "name": 1, "base_url": 1, "revision": 1, "default_headed": 1,
             "keep_browser_open_after_run": 1,
             "capture_failure_snapshot": 1, "browserstack_connection": 1, "execution_device.id": 1,
             "execution_device.last_seen": 1, "execution_device.expires_at": 1,
             "credentials.role": 1, "credentials.password_configured": 1, "credentials.credential_id": 1})
        if not env:
            raise HTTPException(404, "Environment not found in this project.")
        url = env.get("base_url", "")
        host = target_host(url)
        if not browser_offered(payload.browser, project):
            raise HTTPException(409, "The selected browser is unavailable for this environment.")
        if (payload.browser == "device" or (payload.browser == "browserstack" and settings.github_browserstack)) and len(payload.cases) != 1:
            raise HTTPException(422, "Select one approved case for this execution option.")
        source = {}
        if payload.browser == "device":
            device = env.get("execution_device")
            if not project_execution_devices.online(device, utcnow()):
                raise HTTPException(409, "Start the paired device before creating this execution.")
            source["device_id"] = device["id"]
        if payload.browser == "browserstack" and env.get("browserstack_connection") == "own":
            if not github_browserstack.configured(project):
                raise HTTPException(409, "Customer-owned BrowserStack requires hosted automation.")
            account, connection = await browserstack_connections.current_connection(self.db, project)
            source.update(browserstack_connection="own", browserstack_account=account["_id"],
                          browserstack_connection_revision=connection["revision"])
        credential = next((item for item in env.get("credentials", []) if item.get("role") == payload.credential_role
                           and item.get("password_configured") and item.get("credential_id")), None)
        if payload.credential_role and not credential:
            raise HTTPException(422, "Select a current environment role with a saved password.")
        cases = []
        for selected in payload.cases:
            version, reason = await self.design.eligible(project, selected.testcase_id)
            if not version:
                raise HTTPException(409, reason or "A selected case is no longer available for execution.")
            if version["version_id"] != selected.version_id:
                raise HTTPException(409, "A selected case approval changed. Refresh your selection.")
            plan, issues = compile_case(version["case"], url, host, payload.credential_role,
                                        action_library=enabled_action_library())
            cases.append({"testcase_id": selected.testcase_id, "specification": self.design.specification(version), "plan": plan,
                          "issues": issues})
        selection = {**source, "browser": payload.browser, "credential_id": credential["credential_id"] if credential else None,
                    "credential_role": payload.credential_role, "environment": {"host": host, **{key: env.get(key) for key in
                        ("env_id", "name", "env_type", "base_url", "revision")}}}
        selection["environment"]["headed"] = payload.browser in {"local", "device"} and env.get("default_headed") is True
        selection["environment"]["capture_failure_snapshot"] = env.get("capture_failure_snapshot") is True
        if payload.browser == "local" and selection["environment"]["headed"] and env.get("keep_browser_open_after_run") is True:
            selection["environment"]["keep_browser_open_after_run"] = True
        return selection, cases

    async def change_mode(self, project, execution_id, actor, selection):
        require_available()
        scope = {"project_id": project, "execution_id": execution_id}
        row = await self.rows.find_one(scope)
        if not row:
            raise HTTPException(404, "Execution not found in this project.")
        if row.get("mode_locked") or row.get("dispatch_requested_by"):
            raise HTTPException(409, "Change the mode before starting or recording this execution.")
        if (await self.db["test_results"].find_one(scope, {"_id": 1})
                or await self.db["manual_test_snapshots"].find_one(scope, {"_id": 1})):
            raise HTTPException(409, "Results or evidence have already been saved for this execution.")
        old = row["manifest"]
        if old.get("mode") == selection.mode:
            raise HTTPException(409, "Choose a different execution mode.")
        if selection.mode == "automated":
            cases = [SelectedCase(testcase_id=item["testcase_id"], version_id=item["specification"]["version_id"])
                     for item in old["cases"]]
            manifest, states = await self.prepare(project, AutomatedExecutionInput(
                title=old["title"], release_cycle=old["release_cycle"], cases=cases,
                environment_id=selection.environment_id, browser=selection.browser, credential_role=selection.credential_role,
                idempotency_key=execution_id,
            ))
            changes = {"manifest": manifest, "manifest_digest": digest([project, manifest], settings.jwt_secret_key.encode()),
                       "schema_version": POLICY, "case_runs": states, "lifecycle": self.initial_state(states)}
        else:
            env_id = (old.get("environment") or {}).get("env_id")
            manifest = {**{key: old[key] for key in ("title", "release_cycle")}, "mode": "manual", "adapter": "human-report-v1",
                "environment": await self.design.environment(project, env_id),
                "cases": [{"testcase_id": item["testcase_id"], "specification": item["specification"]} for item in old["cases"]]}
            changes = {"manifest": manifest, "manifest_digest": digest(manifest), "schema_version": "manual-execution-v1",
                       "case_runs": [], "lifecycle": "not_started"}
        updated = await self.rows.update_one({**scope, "manifest_digest": row["manifest_digest"], "mode_locked": {"$ne": True}},
            {"$set": changes, "$push": {"mode_history": {"$each": [{"from": old["mode"], "to": selection.mode,
                "at": utcnow(), "by": actor, "previous_manifest_digest": row["manifest_digest"]}], "$slice": -20}}})
        if not updated.matched_count:
            raise HTTPException(409, "The execution changed. Refresh before switching mode.")
        return {"execution_id": execution_id, "mode": selection.mode}

    @staticmethod
    def match(row, fingerprint):
        if not row or row["request_digest"] != fingerprint:
            raise HTTPException(409, "This execution save key was used with different content.")
        return {"execution_id": row["execution_id"]}

    async def control(self, project, execution_id, actor, *, cancel=False, expected_digest=None):
        require_available()
        scope = {"project_id": project, "execution_id": execution_id, "schema_version": POLICY}
        hosted = False
        if not cancel:
            scope["manifest_digest"] = expected_digest
            row = await self.rows.find_one(scope)
            hosted = bool(row and row["manifest"]["browser"] == "browserstack" and settings.github_browserstack)
            fields = {"lifecycle": "queued", "dispatch_requested_by": actor, "queued_at": utcnow(), "mode_locked": True}
            if hosted:
                if not github_browserstack.configured(project):
                    raise HTTPException(409, "Hosted BrowserStack is unavailable for this project.")
                if len(row["case_runs"]) != 1:
                    raise HTTPException(422, "Select one approved case for a hosted BrowserStack execution.")
                fields.update(github_dispatch=True, lease_expires_at=utcnow() + timedelta(minutes=8))
            if row and row["manifest"]["browser"] == "device":
                manifest = row["manifest"]
                env = await self.db["environments"].find_one(
                    {"project_id": project, "env_id": manifest["environment"]["env_id"],
                     "revision": manifest["environment"]["revision"]}, {"execution_device": 1})
                device = (env or {}).get("execution_device")
                if (not settings.project_automation_byo or not project_execution_devices.online(device, utcnow())
                        or device["id"] != manifest["device_id"] or device["owner"] != actor):
                    raise HTTPException(409, "This execution needs an online device paired by your user.")
                fields.update(device_dispatch=device["id"], lease_expires_at=utcnow() + timedelta(minutes=3))
            if row and row["manifest"].get("browserstack_connection") == "own" and not hosted:
                raise HTTPException(409, "Customer-owned BrowserStack requires hosted automation.")
            states = (("not_started", fields),)
        else:
            states = (
                ("running", {"lifecycle": "cancelling"}),
                ("queued", {"lifecycle": "cancelled"}),
                ("not_started", {"lifecycle": "cancelled"}),
            )
        for _ in range(2 if cancel else 1):
            for state, fields in states:
                condition = {**scope, "lifecycle": state}
                if cancel and state != "running":
                    row = await self.rows.find_one(condition)
                    if not row:
                        continue
                    condition["execution_token"] = row.get("execution_token")
                    fields["case_runs"] = [case if case["verdict"] else {"verdict": "cancelled", "checks": {}}
                                           for case in row["case_runs"]]
                updated = await self.rows.find_one_and_update(condition, {"$set": fields},
                                                             return_document=ReturnDocument.AFTER)
                if updated:
                    if hosted:
                        return await self.dispatch_hosted(scope)
                    return {"lifecycle": updated["lifecycle"]}
        current = await self.rows.find_one(scope)
        if not current:
            raise HTTPException(409, "Execution changed or is no longer automated. Refresh before continuing.")
        return {"lifecycle": current["lifecycle"]}

    async def dispatch_hosted(self, scope):
        queued = {**scope, "lifecycle": "queued", "github_dispatch": True}
        try:
            run_id = await github_browserstack.dispatch(scope["project_id"], scope["execution_id"])
        except Exception:
            # The dispatch might have reached GitHub. No job can claim without its registered run ID.
            await self.rows.update_one(queued, {"$set": {"lifecycle": "completed", "case_runs": [
                {"verdict": "blocked", "checks": {},
                 "reason": "The GitHub worker could not be started. Verify the GitHub connection and create a new execution."}]}})
            return {"lifecycle": "completed"}
        updated = await self.rows.update_one(queued, {"$set": {"github_run_id": run_id}})
        return {"lifecycle": "queued" if updated.matched_count else "cancelled"}

    async def close_local_browser(self, project, execution_id):
        require_available()
        result = await self.rows.update_one(
            {"project_id": project, "execution_id": execution_id, "schema_version": POLICY,
             "lifecycle": "running", "manifest.browser": "local", "manifest.environment.headed": True,
             "browser_hold.closes_at": {"$gt": utcnow()}},
            {"$set": {"browser_hold.close_requested": True}},
        )
        if not result.matched_count:
            raise HTTPException(409, "This execution has no browser waiting to close. Refresh for its current status.")
