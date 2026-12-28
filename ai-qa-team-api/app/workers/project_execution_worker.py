"""Explicitly started worker for project-defined browser test executions."""
import asyncio
import argparse
from datetime import datetime, timedelta, timezone
import hmac
import logging
import re
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.services.approved_visual_run import digest
from app.services.automated_executions import EXECUTIONS, LOCAL_BROWSER_HOLD_SECONDS, utcnow, worker_browser_configured
from app.services.project_browser_plan import POLICY, compile_case, require_available, target_host
from app.services.secrets.environment_secrets import read_secrets
from app.services.test_results import TestResults
from app.workers.approved_workflow_worker import SLOT, Stopped, authorize, close_remote
from app.workers.orangehrm_automation_worker import OrangeHRMWorker


RUNNER = Path(__file__).resolve().parents[3] / "visual-runner" / "project_browser.py"
logger = logging.getLogger(__name__)


class ActionLibraryUnavailable(HTTPException):
    def __init__(self):
        super().__init__(409, "The automation action library is disabled on the worker.")


def check_ids(plan):
    return {f"{prefix}:{index}" for prefix, name in (("step", "steps"), ("assertion", "assertions"))
            for index in range(len(plan[name]))}


def pending_outcomes(rows, verdict, reason):
    return [case if case["verdict"] else {"verdict": verdict, "checks": {}, "reason": reason} for case in rows]


async def private_payload(db, row, case, *, external_worker=False):
    project = row["project_id"]
    manifest = row["manifest"]
    if not hmac.compare_digest(row["manifest_digest"], digest([project, manifest], settings.jwt_secret_key.encode())):
        raise HTTPException(409, "Execution approval changed.")
    await authorize(db, row, admin_only=True)
    version, _ = await TestResults(db).eligible(project, case["testcase_id"], allow_archived=True)
    if not version or any(version.get(key) != case["specification"][key] for key in ("version_id", "content_digest")):
        raise HTTPException(409, "The test case approval changed.")
    saved = manifest["environment"]
    env = await db["environments"].find_one({"project_id": project, "env_id": saved["env_id"],
        "revision": saved["revision"], "base_url": saved["base_url"]})
    if not env:
        raise HTTPException(409, "The saved environment changed.")
    url = saved["base_url"]
    host = target_host(url)
    browser = manifest["browser"]
    browser_configured = browser in {"browserstack", "device"} if external_worker else worker_browser_configured(browser)
    if not browser_configured:
        raise HTTPException(409, "The browser is unavailable for this environment.")
    action_library = case["plan"].get("action_library")
    if action_library and not settings.features.project_action_library:
        raise ActionLibraryUnavailable()
    plan, issues = compile_case(version["case"], url, host, manifest["credential_role"], action_library=action_library)
    if issues or plan != case["plan"]:
        raise HTTPException(409, "Review the case before running automation.")
    payload = {"operation": POLICY, "host": host, "url": url, "plan": plan, "browser": "local" if browser == "device" else browser}
    payload["project_step_diagnostics"] = True
    payload["sign_in_timeout_verdict"] = True
    payload["capture_failure_snapshot"] = saved.get("capture_failure_snapshot") is True
    if any(step["action"]["kind"] == "sign_in" for step in plan["steps"]):
        role = manifest["credential_role"]
        credential = next((item for item in env.get("credentials", []) if item.get("role") == role
                           and item.get("credential_id") == manifest["credential_id"]), None)
        password = read_secrets(env)["passwords"].get(role.strip().lower()) if credential else None
        if not credential or not credential.get("username") or not password:
            raise HTTPException(409, "Save credentials for the selected role.")
        payload["credentials"] = {"username": credential["username"], "password": password}
    if browser == "local":
        payload.update(chrome=settings.visual_runner_chrome, driver=settings.visual_runner_driver, headed=saved.get("headed") is True)
        if payload["headed"] and saved.get("keep_browser_open_after_run") is True:
            payload["keep_browser_open_seconds"] = LOCAL_BROWSER_HOLD_SECONDS
    elif browser == "device":
        payload["headed"] = saved.get("headed") is True
        payload["report_local_session"] = True
    elif external_worker and manifest.get("browserstack_connection") == "own":
        from app.services.browserstack_connections import provider_credentials
        payload["provider"] = await provider_credentials(db, project, manifest["browserstack_connection_revision"])
    elif not external_worker:
        payload["provider"] = {"username": settings.browserstack_username, "access_key": settings.browserstack_access_key,
                               "tunnel_binary": settings.browserstack_local_binary}
    return payload


class ProjectExecutionWorker:
    def __init__(self, db):
        self.db = db
        self.rows = db[EXECUTIONS]
        self.slots = db["approved_visual_execution_slots"]

    async def reconcile_remote(self, execution_id):
        require_available()
        if not re.fullmatch(r"[0-9a-f]{32}", execution_id):
            raise ValueError("Invalid execution ID.")
        row = await self.rows.find_one({"execution_id": execution_id, "schema_version": POLICY,
            "manifest.browser": "browserstack", "lifecycle": {"$in": ["cancelled", "completed"]}})
        if not row or not row.get("remote_session_id") or not row.get("execution_token"):
            return False
        from app.services.github_browserstack import slot_for

        lease = {"_id": slot_for(row), "run_id": execution_id, "token": row["execution_token"]}
        if not await self.slots.find_one(lease):
            return False
        if row["manifest"].get("browserstack_connection") == "own":
            from app.services.browserstack_connections import provider_credentials

            provider = await provider_credentials(self.db, row["project_id"], row["manifest"]["browserstack_connection_revision"])
            closed = await close_remote(row["remote_session_id"], credentials=(provider["username"], provider["access_key"]))
        else:
            closed = await close_remote(row["remote_session_id"])
        if not closed:
            return False
        await self.slots.delete_one(lease)
        return True

    async def once(self):
        require_available()
        now = utcnow()
        stale = await self.rows.find_one({"schema_version": POLICY, "lifecycle": {"$in": ["running", "cancelling"]},
                                          "github_dispatch": {"$exists": False}, "device_dispatch": {"$exists": False},
                                          "lease_expires_at": {"$lte": now}})
        if stale:
            scope = {"_id": stale["_id"], "execution_token": stale["execution_token"], "lifecycle": stale["lifecycle"]}
            await self.rows.update_one(scope, {"$set": {"lifecycle": "completed", "browser_hold": None,
                "case_runs": pending_outcomes(stale["case_runs"], "needs_review", "Worker interrupted. Verify browser cleanup.")}})
        for browser, slot_id in (("local", "orangehrm-pilot-local-v1"), ("browserstack", SLOT)):
            if not worker_browser_configured(browser):
                continue
            filters = {"schema_version": POLICY, "lifecycle": "queued", "manifest.browser": browser,
                       "github_dispatch": {"$exists": False}}
            row = await self.rows.find_one(filters, sort=[("queued_at", 1), ("_id", 1)])
            if row and await self.run_case(row, slot_id, now):
                return True
        return False

    async def run_case(self, row, slot_id, now):
        index = next((index for index, case in enumerate(row["case_runs"]) if case["verdict"] is None), None)
        if index is None:
            return False
        token = uuid4().hex
        lease = {"_id": slot_id, "run_id": row["execution_id"], "token": token}
        fence = {"_id": row["_id"], "project_id": row["project_id"], "execution_token": token}
        await self.slots.delete_one({"_id": slot_id, "expires_at": {"$lte": now}})
        try:
            await self.slots.insert_one({**lease, "expires_at": now + timedelta(seconds=30)})
        except DuplicateKeyError:
            return False
        active = None
        cleanup = True
        reason = None
        checks = {}
        step_reasons = {}
        failure_evidence = {}
        remote = None
        interrupted = False
        holding_started = False
        plan = None

        async def checkpoint():
            require_available()
            current = await self.rows.find_one({**fence, "lifecycle": "running"}, {"browser_hold": 1})
            if not current or not await self.slots.find_one(lease):
                raise Stopped()
            return bool((current.get("browser_hold") or {}).get("close_requested"))

        async def session_event(identity):
            nonlocal remote
            remote = identity
            await self.rows.update_one(fence, {"$set": {"remote_session_id": identity}})

        try:
            active = await self.rows.find_one_and_update(
                {"_id": row["_id"], "lifecycle": "queued", f"case_runs.{index}.verdict": None},
                {"$set": {"lifecycle": "running", "execution_token": token,
                          "lease_expires_at": now + timedelta(seconds=160), "remote_session_id": None}},
                return_document=ReturnDocument.AFTER)
            if not active:
                return False
            testcase = active["manifest"]["cases"][index]["testcase_id"]
            logger.info("Execution %s | %s | started", row["execution_id"], testcase)
            payload = await private_payload(self.db, active, active["manifest"]["cases"][index])
            if any(case["verdict"] is None for case in active["case_runs"][index + 1:]):
                payload.pop("keep_browser_open_seconds", None)
            hold_seconds = payload.get("keep_browser_open_seconds", 0)
            plan = payload["plan"]
            keys = check_ids(plan)
            held = await self.slots.update_one({**lease, "expires_at": {"$gt": utcnow()}},
                {"$set": {"expires_at": datetime(9999, 1, 1, tzinfo=timezone.utc)}})
            if not held.matched_count:
                raise Stopped()
            await checkpoint()
            cleanup = False
            async with asyncio.timeout(90) as budget:
                async def browser_opened():
                    nonlocal holding_started
                    closes_at = utcnow() + timedelta(seconds=hold_seconds)
                    updated = await self.rows.update_one({**fence, "lifecycle": "running"}, {"$set": {
                        "browser_hold": {"closes_at": closes_at, "close_requested": False},
                        "lease_expires_at": closes_at + timedelta(seconds=15),
                    }})
                    if not updated.matched_count:
                        raise Stopped()
                    holding_started = True
                    budget.reschedule(asyncio.get_running_loop().time() + hold_seconds + 15)

                checks, cleanup = await OrangeHRMWorker.execute(payload, checkpoint, session_event,
                                                               runner=RUNNER, check_keys=keys, sign_in_details=step_reasons,
                                                               failure_evidence=failure_evidence,
                                                               browser_opened=browser_opened if hold_seconds else None)
        except asyncio.CancelledError:
            interrupted = True
            reason = "Worker interrupted. Browser actions are never replayed."
            raise
        except Stopped:
            interrupted = True
            reason = "Run stopped. Browser actions are never replayed."
        except ActionLibraryUnavailable as error:
            reason = error.detail
        except HTTPException:
            reason = "The approved case, environment, access, or browser configuration changed."
        except TimeoutError:
            reason = ("Chrome did not close within the inspection limit." if holding_started
                      else "The browser run exceeded its 90-second limit. Browser actions were not replayed.")
        except Exception:
            reason = "The worker could not confirm the browser result."
        finally:
            if not cleanup and remote:
                cleanup = await close_remote(remote)
            if active:
                cases = list(active["case_runs"])
                if not cleanup:
                    verdict = "needs_review"
                    reason = " ".join(filter(None, (reason, "Browser cleanup could not be confirmed.")))
                elif checks and all(result == "passed" for result in checks.values()):
                    verdict = "passed"
                elif "failed" in checks.values():
                    verdict = "failed"
                elif "needs_review" in checks.values() or interrupted:
                    verdict = "needs_review"
                else:
                    verdict = "blocked"
                cases[index] = {"verdict": verdict, "checks": checks, "reason": reason, "step_reasons": step_reasons}
                if verdict == "failed" and failure_evidence:
                    cases[index]["automatic_snapshot"] = failure_evidence
                if not cleanup or interrupted:
                    cases = pending_outcomes(cases, "needs_review", "Execution stopped before this case started.")
                next_state = "queued" if any(case["verdict"] is None for case in cases) else "completed"
                completed = await self.rows.update_one({**fence, "lifecycle": "running"},
                    {"$set": {"lifecycle": next_state, "case_runs": cases, "browser_hold": None}})
                cancelled = list(active["case_runs"])
                cancelled[index] = {**{key: value for key, value in cases[index].items() if key != "automatic_snapshot"},
                                    "verdict": "cancelled"}
                cancelled_update = await self.rows.update_one({**fence, "lifecycle": "cancelling"}, {"$set": {
                    "lifecycle": "cancelled", "browser_hold": None,
                    "case_runs": pending_outcomes(cancelled, "cancelled", "Execution cancelled."),
                }})
                if completed.matched_count or cancelled_update.matched_count:
                    for step_index, step in enumerate(plan["steps"] if plan else []):
                        identity = f"step:{step_index}"
                        logger.info("Execution %s | %s | step %d %s | %s%s", row["execution_id"], testcase,
                                    step_index + 1, step["action"]["kind"], checks.get(identity, "not_run"),
                                    f" | {step_reasons[identity]}" if identity in step_reasons else "")
                    for assertion_index in range(len(plan["assertions"]) if plan else 0):
                        identity = f"assertion:{assertion_index}"
                        logger.info("Execution %s | %s | additional check %d | %s", row["execution_id"], testcase,
                                    assertion_index + 1, checks.get(identity, "not_run"))
                    logger.info("Execution %s | %s | %s%s", row["execution_id"], testcase,
                                "cancelled" if cancelled_update.matched_count else verdict,
                                f" | {reason}" if reason else "")
            if cleanup:
                await self.slots.delete_one(lease)
        return active is not None


async def main(reconcile_remote=None):
    from app.db.connection import db
    worker = ProjectExecutionWorker(db)
    if reconcile_remote:
        if not await worker.reconcile_remote(reconcile_remote):
            raise RuntimeError("Browser cleanup was not confirmed.")
        print("Browser cleanup confirmed.", flush=True)
        return
    while True:
        await worker.once()
        await asyncio.sleep(0.5)


if __name__ == "__main__":
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    parser = argparse.ArgumentParser()
    parser.add_argument("--reconcile-remote", help="Confirm cleanup of a stopped BrowserStack session")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.reconcile_remote))
    except (KeyboardInterrupt, Exception):
        raise SystemExit("Project automation worker stopped. Check Test Execution for status.") from None
