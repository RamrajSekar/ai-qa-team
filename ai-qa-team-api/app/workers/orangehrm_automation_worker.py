"""Explicitly started dev worker for the fixed OrangeHRM pilot."""
import asyncio
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.services.approved_visual_run import digest
from app.services.automation_preview import LOGIN_URL
from app.services.manual_test_snapshots import MAX_AUTOMATIC_BASE64, automatic_snapshot
from app.services.orangehrm_automation import OPERATION, RUNS, OrangeHRMRuns, RunSelection, require_pilot
from app.services.secrets.environment_secrets import read_secrets
from app.workers.approved_workflow_worker import SESSION, SLOT, Stopped, authorize, close_remote


RUNNER = Path(__file__).resolve().parents[3] / "visual-runner" / "orangehrm_pilot.py"
STATES = {"passed", "failed", "blocked", "needs_review", "not_run"}
CHECKS = {"sign_in", "dashboard"}
SIGN_IN_REASONS = {
    "sign_in_before_submit": ("needs_review", "The worker could not safely complete the sign-in form. It did not submit the login."),
    "sign_in_submit_unconfirmed": ("needs_review", "The login submission could not be confirmed. The worker did not retry it."),
    "sign_in_check_unavailable": ("needs_review", "The login was submitted, but the browser could not complete the expected result check."),
    "dashboard_timeout": ("needs_review", "The login was submitted, but the Dashboard heading did not appear within the 15-second check window."),
    "sign_in_check_timeout": ("needs_review", "The login was submitted, but the expected result was not observed within the 15-second check window."),
    "sign_in_expected_result_missing": ("failed", "The browser could read the page after submitting sign-in, but the expected result was still missing after 15 seconds."),
    "sign_in_rejected": ("failed", "OrangeHRM reported invalid credentials after sign-in."),
}

PROJECT_STEP_REASONS = {
    "control_disabled": ({"click", "choose_dropdown_option"}, "failed",
                         "The browser found the approved control, but it stayed disabled through the wait."),
    "click_target_unavailable": ({"click"}, "blocked",
                                 "The browser could not identify one visible, enabled target for this click."),
    "dropdown_target_unavailable": ({"choose_dropdown_option"}, "blocked",
                                     "The browser could not identify one visible, enabled dropdown with the approved label."),
    "dropdown_option_unavailable": ({"choose_dropdown_option"}, "blocked",
                                     "The browser could not identify one enabled option in the approved dropdown."),
    "dropdown_observation_unavailable": ({"choose_dropdown_option"}, "blocked",
                                          "The browser clicked the option, but could not read the resulting selection."),
    "dropdown_selection_not_observed": ({"choose_dropdown_option"}, "failed",
                                        "The browser clicked the option, but the dropdown still showed a different value."),
}


def sign_in_messages(reasons, checks, sign_in_steps):
    if not isinstance(reasons, dict) or not reasons.keys() <= sign_in_steps:
        raise RuntimeError("Invalid sign-in diagnostics")
    messages = {}
    for identity, code in reasons.items():
        if not isinstance(code, str) or code not in SIGN_IN_REASONS or checks[identity] != SIGN_IN_REASONS[code][0]:
            raise RuntimeError("Invalid sign-in diagnostic")
        messages[identity] = SIGN_IN_REASONS[code][1]
    return messages


def project_step_messages(reasons, checks, step_actions):
    if not isinstance(reasons, dict) or not reasons.keys() <= step_actions.keys():
        raise RuntimeError("Invalid project step diagnostics")
    sign_in_steps = {identity for identity, action in step_actions.items() if action == "sign_in"}
    messages = sign_in_messages({key: value for key, value in reasons.items() if key in sign_in_steps},
                                checks, sign_in_steps)
    for identity in reasons.keys() - sign_in_steps:
        code = reasons[identity]
        if not isinstance(code, str) or code not in PROJECT_STEP_REASONS:
            raise RuntimeError("Invalid project step diagnostic")
        actions, result, message = PROJECT_STEP_REASONS[code]
        if step_actions[identity] not in actions or checks.get(identity) != result:
            raise RuntimeError("Invalid project step diagnostic")
        messages[identity] = message
    return messages


async def private_payload(db, row, selection):
    expected = digest([OPERATION, row["project_id"], row["dispatch_requested_by"], row["manifest"]],
                      settings.jwt_secret_key.encode())
    if (not hmac.compare_digest(row.get("manifest_digest", ""), expected)
            or row["testcase_id"] != row["manifest"]["testcase_id"] or row["browser"] != selection.browser):
        raise HTTPException(409, "Automation manifest changed.")
    await authorize(db, row, admin_only=True)
    await OrangeHRMRuns(db).validate(row["project_id"], row["testcase_id"], selection)
    revision = selection.environment_revision
    doc = await db["environments"].find_one({
        "project_id": row["project_id"], "env_id": selection.environment_id, "base_url": LOGIN_URL,
        "revision": revision,
    })
    if not doc:
        raise HTTPException(409, "Environment changed before launch.")
    match = next((item for item in doc.get("credentials", [])
                  if item.get("role") == selection.role and item.get("password_configured")), None)
    if not match:
        raise HTTPException(409, "The environment role no longer has a saved password.")
    password = read_secrets(doc)["passwords"].get(selection.role.strip().lower())
    if not password or not match.get("username"):
        raise HTTPException(409, "Save the environment credentials before launching.")
    payload = {"operation": OPERATION, "browser": selection.browser,
               "credentials": {"username": match["username"], "password": password}}
    if selection.browser == "local":
        payload.update(chrome=settings.visual_runner_chrome, driver=settings.visual_runner_driver)
    else:
        payload["provider"] = {"username": settings.browserstack_username, "access_key": settings.browserstack_access_key,
                               "proxy": settings.orangehrm_browserstack_proxy}
    return payload


class OrangeHRMWorker:
    def __init__(self, db):
        self.db = db
        self.runs = db[RUNS]
        self.slots = db["approved_visual_execution_slots"]

    @staticmethod
    async def execute(payload, checkpoint, session_event, *, runner=RUNNER, check_keys=CHECKS, sign_in_details=None,
                      failure_evidence=None, browser_opened=None):
        launch = "import runpy, sys; sys.path.insert(0, sys.argv[1]); runpy.run_path(sys.argv[2], run_name='__main__')"
        env = {key: value for key, value in os.environ.items() if key.upper() in {
            "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE",
        }}
        capture = failure_evidence is not None and payload.get("capture_failure_snapshot") is True
        process = await asyncio.create_subprocess_exec(settings.visual_runner_python, "-I", "-c", launch,
            str(runner.parent), str(runner), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env=env, limit=8192 + MAX_AUTOMATIC_BASE64 if capture else 8192)
        try:
            browser = payload["browser"]
            step_actions = {f"step:{index}": step["action"]["kind"]
                            for index, step in enumerate(payload["plan"]["steps"])} if sign_in_details is not None else {}
            process.stdin.write((json.dumps(payload) + "\n").encode())
            payload.clear()
            await process.stdin.drain()
            if browser_opened is None:
                process.stdin.close()
            session_seen = False
            hold_seen = False
            pending = asyncio.create_task(process.stdout.readline())
            try:
                while True:
                    close_requested = await checkpoint()
                    if hold_seen and close_requested and not process.stdin.is_closing():
                        # Closing the private pipe wakes the runner's bounded hold.
                        process.stdin.close()
                    done, _ = await asyncio.wait({pending}, timeout=0.25)
                    if not done:
                        continue
                    event = json.loads(pending.result())
                    if event.get("event") == "session" and not session_seen and SESSION.fullmatch(event.get("id", "")):
                        session_seen = True
                        await session_event(event["id"])
                        pending = asyncio.create_task(process.stdout.readline())
                        continue
                    if event.get("event") == "browser_open" and browser_opened is not None and not hold_seen:
                        hold_seen = True
                        await browser_opened()
                        pending = asyncio.create_task(process.stdout.readline())
                        continue
                    checks = event.get("checks")
                    if (event.get("event") != "result" or type(event.get("cleanup")) is not bool
                            or not isinstance(checks, dict) or set(checks) != check_keys
                            or not all(isinstance(status, str) and status in STATES for status in checks.values())):
                        raise RuntimeError("Invalid pilot result")
                    if ((checks.get("dashboard") == "passed" and checks.get("sign_in") != "passed")
                            or (browser == "browserstack" and not session_seen and "passed" in checks.values())):
                        raise RuntimeError("Unverified pilot result")
                    await process.wait()
                    if process.returncode:
                        raise RuntimeError("Pilot process ended unexpectedly")
                    if sign_in_details is not None:
                        sign_in_details.update(project_step_messages(event.get("step_reasons", {}), checks, step_actions))
                    if capture:
                        snapshot = automatic_snapshot(event.get("snapshot"), checks)
                        if snapshot and step_actions.get(snapshot["step"]) != "sign_in":
                            failure_evidence.update(snapshot)
                    return checks, event["cleanup"]
            finally:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        finally:
            if not process.stdin.is_closing():
                process.stdin.close()
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def once(self):
        require_pilot()
        now = datetime.now(timezone.utc)
        await self.runs.update_many({"state": {"$in": ["running", "cancelling"]}, "lease_expires_at": {"$lte": now}},
            {"$set": {"state": "completed", "verdict": "needs_review", "reason": "Worker interrupted. Cleanup requires review.",
                      "cleanup_confirmed": False, "finished_at": now}})
        for browser, slot_id in (("local", "orangehrm-pilot-local-v1"), ("browserstack", SLOT)):
            candidate = await self.runs.find_one({"operation": OPERATION, "browser": browser, "state": "queued"},
                                                 sort=[("created_at", 1), ("_id", 1)])
            if candidate and await self.run_candidate(candidate, slot_id, now):
                return True
        return False

    async def run_candidate(self, candidate, slot_id, now):
        token = uuid4().hex
        lease = {"_id": slot_id, "run_id": candidate["run_id"], "token": token}
        query = {"_id": candidate["_id"], "project_id": candidate["project_id"]}
        await self.slots.delete_one({"_id": slot_id, "expires_at": {"$lte": now}})
        try:
            # A crash before claim cannot strand an unopened browser slot.
            await self.slots.insert_one({**lease, "expires_at": now + timedelta(seconds=30)})
        except DuplicateKeyError:
            return False
        row = None
        cleanup = True
        checks = {"sign_in": "not_run", "dashboard": "not_run"}
        reason = None
        remote_id = None
        fence = {**query, "execution_token": token}

        async def checkpoint():
            require_pilot()
            if not await self.runs.find_one({**fence, "state": "running"}) or not await self.slots.find_one(lease):
                raise Stopped()

        async def session_event(identity):
            nonlocal remote_id
            remote_id = identity
            await self.runs.update_one(fence, {"$set": {"remote_session_id": identity}})

        try:
            row = await self.runs.find_one_and_update({**query, "state": "queued"},
                {"$set": {"state": "running", "execution_token": token, "lease_expires_at": now + timedelta(seconds=160)}},
                return_document=ReturnDocument.AFTER)
            if not row:
                return False
            selection = RunSelection.model_validate({key: value for key, value in row["manifest"].items() if key != "testcase_id"})
            payload = await private_payload(self.db, row, selection)
            held = await self.slots.update_one({**lease, "expires_at": {"$gt": datetime.now(timezone.utc)}},
                {"$set": {"expires_at": datetime(9999, 1, 1, tzinfo=timezone.utc)}})
            if not held.matched_count:
                raise Stopped()
            await checkpoint()
            cleanup = False
            async with asyncio.timeout(90):
                checks, cleanup = await self.execute(payload, checkpoint, session_event)
        except Stopped:
            reason = "Run was stopped. An interrupted submit is never retried."
        except asyncio.CancelledError:
            reason = "Worker interrupted. An interrupted submit is never retried."
            raise
        except HTTPException:
            reason = "Review the approved test, environment, browser setup, and project access."
        except Exception:
            reason = "The worker could not confirm all browser results."
        finally:
            if not cleanup and remote_id:
                cleanup = await close_remote(remote_id)
            if row:
                verdict = "needs_review" if not cleanup else (
                    "passed" if all(status == "passed" for status in checks.values()) else
                    "failed" if "failed" in checks.values() else
                    "needs_review" if "needs_review" in checks.values() else "blocked")
                fields = {"state": "completed", "verdict": verdict, "checks": checks, "cleanup_confirmed": cleanup,
                          "reason": reason if cleanup else "Browser cleanup could not be confirmed.",
                          "finished_at": datetime.now(timezone.utc)}
                for state in ("running", "cancelling"):
                    final = {**fields, "state": "cancelled", "verdict": "cancelled"} if state == "cancelling" else fields
                    await self.runs.update_one({**fence, "state": state}, {"$set": final})
            if cleanup:
                await self.slots.delete_one(lease)
        return row is not None


async def main():
    from app.db.connection import db
    worker = OrangeHRMWorker(db)
    while True:
        await worker.once()
        await asyncio.sleep(0.5)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, Exception):
        raise SystemExit("OrangeHRM worker stopped. Check Test Execution for run status.") from None
