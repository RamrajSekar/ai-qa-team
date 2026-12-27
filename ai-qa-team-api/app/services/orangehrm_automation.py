"""One versioned, development-only OrangeHRM sign-in operation."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, StringConstraints
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.models.approved_visual_run import Contract, RequestKey
from app.services.approved_visual_run import digest
from app.services.automation_preview import LOGIN_URL, orangehrm_preview
from app.utils.feature_flags import require_features


RUNS = "orangehrm_automation_runs"
OPERATION = "orangehrm-sign-in-v1"
ACTION_ORDER = ("Open the configured login page", "Enter the environment username in Username",
                "Enter the environment password in Password", "Click Login")


class RunSelection(Contract):
    version_id: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
    environment_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
    environment_revision: int = Field(ge=1)
    role: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    browser: Literal["local", "browserstack"]
    idempotency_key: RequestKey


def require_pilot():
    require_features("test_generation", "automation_preview", "orangehrm_automation")
    if settings.app_env.lower() not in {"development", "local", "test"} or settings.features.platform_customer_deletion:
        raise HTTPException(403, "OrangeHRM automation is available in development only.")


def compile_pilot(preview):
    """Accept the exact sign-in sequence and only supported, correctly placed assertions."""
    actions, checks = [], []
    for step in preview["steps"]:
        if not step["proposed_actions"] or not step["proposed_check"]:
            return False
        actions.extend(step["proposed_actions"])
        checks.append((len(actions), step["proposed_check"]))
    if tuple(actions) == ACTION_ORDER[1:]:
        actions.insert(0, ACTION_ORDER[0])
        checks = [(index + 1, check) for index, check in checks]
    if tuple(actions) != ACTION_ORDER or preview["has_cleanup"]:
        return False
    if not checks or checks[-1] != (4, "Dashboard heading is visible"):
        return False
    if any(pair not in {(1, "Login form is visible"), (4, "Dashboard heading is visible")} for pair in checks):
        return False
    return all(item["proposed_check"] == "Dashboard heading is visible" for item in preview["additional_expectations"])


def require_browser(browser):
    if not settings.visual_runner_python:
        raise HTTPException(409, "Configure the development browser runner first.")
    if browser == "local" and not all((settings.visual_runner_chrome, settings.visual_runner_driver)):
        raise HTTPException(409, "Local Chrome requires matching Chrome and ChromeDriver on the worker machine.")
    if browser == "browserstack" and not all((settings.browserstack_username, settings.browserstack_access_key,
                                             settings.orangehrm_browserstack_proxy)):
        raise HTTPException(409, "BrowserStack requires provider credentials and a qualified OrangeHRM-only proxy.")


class OrangeHRMRuns:
    def __init__(self, db):
        self.db = db
        self.runs = db[RUNS]

    @staticmethod
    def public(run):
        keys = ("run_id", "state", "browser", "verdict", "checks", "reason", "created_at", "finished_at", "cleanup_confirmed")
        return {key: run[key] for key in keys if key in run} if run else None

    async def roles(self, project, environment):
        require_pilot()
        doc = await self.db["environments"].find_one(
            {"project_id": project, "env_id": environment, "base_url": LOGIN_URL},
            {"_id": 0, "credentials.role": 1, "credentials.password_configured": 1, "credentials.credential_id": 1},
        )
        if not doc:
            raise HTTPException(404, "OrangeHRM environment not found in this project.")
        return [item["role"] for item in doc.get("credentials", []) if item.get("password_configured") and item.get("credential_id")]

    async def validate(self, project, testcase, selection):
        require_pilot()
        require_browser(selection.browser)
        preview = await orangehrm_preview(self.db, project, testcase, selection.environment_id)
        if preview["version_id"] != selection.version_id or preview["environment_revision"] != selection.environment_revision:
            raise HTTPException(409, "The approved test or environment changed. Refresh the preview.")
        if not compile_pilot(preview):
            raise HTTPException(422, "This pilot runs approved sign-in steps and the dashboard visibility check. Review unsupported steps before running.")
        if selection.role not in await self.roles(project, selection.environment_id):
            raise HTTPException(422, "Select an environment role with a saved password.")

    async def start(self, project, testcase, actor, selection):
        require_pilot()
        run_id = digest([OPERATION, project, actor, selection.idempotency_key])
        query = {"_id": run_id, "project_id": project}
        manifest = {"testcase_id": testcase, **selection.model_dump()}
        existing = await self.runs.find_one(query)
        if existing:
            if existing["manifest"] != manifest:
                raise HTTPException(409, "This run key already identifies another selection.")
            return self.public(existing)
        await self.validate(project, testcase, selection)
        row = {**query, "run_id": run_id, "operation": OPERATION, "dispatch_requested_by": actor,
               "testcase_id": testcase, "manifest": manifest,
               "manifest_digest": digest([OPERATION, project, actor, manifest], settings.jwt_secret_key.encode()),
               "browser": selection.browser, "state": "queued",
               "created_at": datetime.now(timezone.utc), "checks": {}, "verdict": None}
        try:
            await self.runs.insert_one(row)
        except DuplicateKeyError:
            return await self.start(project, testcase, actor, selection)
        return self.public(row)

    async def latest(self, project, testcase):
        require_pilot()
        return self.public(await self.runs.find_one({"project_id": project, "testcase_id": testcase},
                                                    sort=[("created_at", -1), ("_id", -1)]))

    async def cancel(self, project, run_id):
        require_pilot()
        for state, changes in (("queued", {"state": "cancelled", "verdict": "cancelled", "finished_at": datetime.now(timezone.utc)}),
                               ("running", {"state": "cancelling"})):
            row = await self.runs.find_one_and_update({"_id": run_id, "project_id": project, "state": state},
                {"$set": changes}, return_document=ReturnDocument.AFTER)
            if row:
                return self.public(row)
        row = await self.runs.find_one({"_id": run_id, "project_id": project})
        if not row:
            raise HTTPException(404, "Automation run not found in this project.")
        return self.public(row)
