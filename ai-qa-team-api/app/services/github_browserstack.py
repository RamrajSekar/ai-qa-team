"""Dispatch and authorize the internal GitHub-hosted BrowserStack worker."""
import base64
from datetime import timedelta
import logging
import re
from time import time

from cryptography.hazmat.primitives.serialization import load_der_private_key
import httpx
import jwt
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.services.project_browser_plan import POLICY, require_available


REPOSITORY = "RamrajSekar/ai-qa-team"
WORKFLOW = ".github/workflows/browserstack-probe.yml"
AUDIENCE = "aiqa-browserstack-worker"
ISSUER = "https://token.actions.githubusercontent.com"
KEYS = jwt.PyJWKClient(f"{ISSUER}/.well-known/jwks", timeout=5)
logger = logging.getLogger(__name__)
APP_KEY_PEM = re.compile(r"-----BEGIN (?P<label>RSA PRIVATE KEY|PRIVATE KEY)-----"
                         r"(?P<body>[A-Za-z0-9+/=\s]+)-----END (?P=label)-----")


def configured(project):
    return bool(settings.github_browserstack and settings.project_automation_browserstack_enabled
                and project == settings.github_browserstack_project and settings.github_browserstack_repository_id
                and settings.github_browserstack_app_id and settings.github_browserstack_installation_id
                and settings.github_browserstack_private_key)


async def dispatch(project, execution_id):
    now = int(time())
    stage = "app_signing_key"
    status = None
    try:
        pem = settings.github_browserstack_private_key.get_secret_value().replace(r"\n", "\n").replace(r"\r", "\r")
        match = APP_KEY_PEM.fullmatch(pem.strip())
        if not match:
            raise ValueError("Expected a GitHub App private key in PEM format")
        key = load_der_private_key(base64.b64decode("".join(match["body"].split()), validate=True), password=None)
        app_token = jwt.encode({"iat": now - 30, "exp": now + 300, "iss": settings.github_browserstack_app_id},
                               key, algorithm="RS256")
        stage = "installation_token"
        async with httpx.AsyncClient(base_url="https://api.github.com", timeout=8,
                headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"}) as client:
            grant = await client.post(f"/app/installations/{settings.github_browserstack_installation_id}/access_tokens",
                headers={"Authorization": f"Bearer {app_token}"},
                json={"repository_ids": [settings.github_browserstack_repository_id], "permissions": {"actions": "write"}})
            status = grant.status_code
            grant.raise_for_status()
            installation_token = grant.json()["token"]
            stage = "workflow_dispatch"
            status = None
            reply = await client.post(f"/repos/{REPOSITORY}/actions/workflows/browserstack-probe.yml/dispatches",
                headers={"Authorization": f"Bearer {installation_token}"},
                json={"ref": settings.github_browserstack_ref, "inputs": {"execution": execution_id, "project": project}})
            status = reply.status_code
            reply.raise_for_status()
            run_id = reply.json()["workflow_run_id"]
            if type(run_id) is not int or run_id < 1:
                raise ValueError("Invalid GitHub run identity")
            return str(run_id)
    except Exception as error:
        logger.warning("BrowserStack dispatch stopped: stage=%s status=%s error_type=%s",
                       stage, status, type(error).__name__)
        raise


def verified_run(project, authorization):
    require_available()
    if not configured(project):
        raise HTTPException(404, "Hosted BrowserStack is unavailable.")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 8192:
        raise HTTPException(401, "Invalid worker identity.")
    ref = f"refs/heads/{settings.github_browserstack_ref}"
    try:
        key = KEYS.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER, audience=AUDIENCE,
                            options={"require": ["exp", "iat", "nbf", "sub"]})
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid worker identity.") from None
    expected = {"repository": REPOSITORY, "repository_id": str(settings.github_browserstack_repository_id),
                "workflow_ref": f"{REPOSITORY}/{WORKFLOW}@{ref}", "ref": ref,
                "event_name": "workflow_dispatch", "runner_environment": "github-hosted", "run_attempt": "1"}
    if any(claims.get(field) != value for field, value in expected.items()):
        raise HTTPException(403, "Worker identity is outside the hosted BrowserStack policy.")
    run_id = claims.get("run_id")
    if not isinstance(run_id, str) or not run_id.isascii() or not run_id.isdecimal():
        raise HTTPException(403, "Invalid workflow run identity.")
    return run_id


def scope_for(project, execution_id):
    return {"project_id": project, "execution_id": execution_id, "schema_version": POLICY,
            "manifest.browser": "browserstack", "github_dispatch": True}


def slot_for(row):
    from app.workers.approved_workflow_worker import SLOT

    if row.get("device_dispatch"):
        return "project-browser-device:" + row["device_dispatch"]
    if row["manifest"].get("browserstack_connection") == "own":
        return "project-browser-account:" + row["manifest"]["browserstack_account"]
    return SLOT


async def expire(rows, scope):
    from app.services.automated_executions import utcnow

    now = utcnow()
    row = await rows.find_one({**scope, "lifecycle": {"$in": ["queued", "running", "cancelling"]},
                               "lease_expires_at": {"$lte": now}})
    if not row:
        return
    queued = row["lifecycle"] == "queued"
    cancelled = row["lifecycle"] == "cancelling"
    reason = ("The worker did not claim this execution in time." if queued else
              "The worker stopped reporting. Browser cleanup requires confirmation.")
    verdict = "cancelled" if cancelled else "blocked" if queued else "needs_review"
    await rows.update_one({**scope, "lifecycle": row["lifecycle"], "lease_expires_at": {"$lte": now}},
        {"$set": {"lifecycle": "cancelled" if cancelled else "completed",
                  "case_runs": [{"verdict": verdict, "checks": {}, "reason": reason}]}})


async def claim(db, rows, scope, run_id, *, binding="github_run_id"):
    from app.services.automated_executions import utcnow
    from app.workers.project_execution_worker import private_payload

    await expire(rows, scope)
    row = await rows.find_one({**scope, "lifecycle": "queued"})
    if not row or (row.get(binding) and row[binding] != run_id):
        raise HTTPException(409, "Execution is no longer claimable.")
    if not row.get(binding):
        raise HTTPException(425, "Still assigning this execution to the worker.")
    if len(row["manifest"]["cases"]) != 1 or len(row["case_runs"]) != 1:
        raise HTTPException(409, "Hosted BrowserStack supports one approved case per run.")
    try:
        payload = await private_payload(db, row, row["manifest"]["cases"][0], external_worker=True)
    except HTTPException:
        await rows.update_one({**scope, "lifecycle": "queued", binding: run_id},
            {"$set": {"lifecycle": "completed", "case_runs": [{"verdict": "blocked", "checks": {},
                      "reason": "The approved case, environment or project access changed. Create a new execution."}]}})
        raise HTTPException(409, "The approved case is no longer ready.") from None
    slots = db["approved_visual_execution_slots"]
    lease = {"_id": slot_for(row), "run_id": row["execution_id"], "token": run_id}
    now = utcnow()
    opens_before = now + timedelta(seconds=30)
    await slots.delete_one({"_id": lease["_id"], "expires_at": {"$lte": now}})
    try:
        await slots.insert_one({**lease, "expires_at": opens_before})
    except DuplicateKeyError:
        raise HTTPException(425, "Waiting for browser capacity.") from None
    updated = await rows.find_one_and_update(
        {**scope, "lifecycle": "queued", binding: run_id, "lease_expires_at": {"$gt": now}},
        {"$set": {"lifecycle": "running", "execution_token": run_id, "lease_expires_at": now + timedelta(seconds=150)}},
        return_document=ReturnDocument.AFTER)
    if not updated:
        await slots.delete_one(lease)
        raise HTTPException(409, "Execution is no longer claimable.")
    held = await slots.update_one({**lease, "expires_at": {"$gt": utcnow()}}, {"$unset": {"expires_at": ""}})
    if not held.matched_count:
        raise HTTPException(409, "BrowserStack capacity changed before launch.")
    return payload


async def finish(db, rows, scope, run_id, report, *, binding="github_run_id"):
    from app.services.automated_executions import utcnow
    from app.services.manual_test_snapshots import automatic_snapshot
    from app.workers.orangehrm_automation_worker import project_step_messages
    from app.workers.project_execution_worker import check_ids

    fence = {**scope, binding: run_id, "execution_token": run_id}
    row = await rows.find_one({**fence, "lifecycle": {"$in": ["running", "cancelling"]},
                               "lease_expires_at": {"$gt": utcnow()}})
    if not row:
        raise HTTPException(409, "The execution lease expired.")
    plan = row["manifest"]["cases"][0]["plan"]
    checks = report.checks
    if checks and checks.keys() != check_ids(plan):
        raise HTTPException(422, "The report does not cover the approved checks.")
    step_actions = {f"step:{index}": step["action"]["kind"] for index, step in enumerate(plan["steps"])}
    sign_in_steps = {identity for identity, action in step_actions.items() if action == "sign_in"}
    try:
        messages = project_step_messages(report.step_reasons, checks, step_actions)
    except (RuntimeError, KeyError):
        raise HTTPException(422, "Invalid browser step diagnostics.") from None
    if "passed" in checks.values() and not row.get("remote_session_id"):
        raise HTTPException(422, "Browser session was not registered.")
    confirmed = report.cleanup
    verdict, reason = "needs_review", "The worker could not confirm the execution result."
    if not confirmed:
        reason = "Browser cleanup requires confirmation."
    elif checks and all(value == "passed" for value in checks.values()):
        verdict, reason = "passed", None
    elif "failed" in checks.values():
        verdict, reason = "failed", None
    case = {"checks": checks, "step_reasons": messages, "reason": reason, "verdict": verdict}
    snapshot = getattr(report, "snapshot", None)
    evidence = None
    if (snapshot and verdict == "failed" and row.get("remote_session_id") and not sign_in_steps.intersection(messages)
            and row["manifest"].get("environment", {}).get("capture_failure_snapshot") is True
            and snapshot.step not in sign_in_steps):
        evidence = automatic_snapshot(snapshot.model_dump(), checks)
    for active, terminal in (("cancelling", "cancelled"), ("running", "completed"), ("cancelling", "cancelled")):
        result = {**case, "verdict": "cancelled" if active == "cancelling" else verdict}
        if evidence and active == "running":
            result["automatic_snapshot"] = evidence
        changed = await rows.update_one({**fence, "lifecycle": active, "lease_expires_at": {"$gt": utcnow()}},
            {"$set": {"lifecycle": terminal, "case_runs": [result]}})
        if changed.matched_count:
            if confirmed:
                await db["approved_visual_execution_slots"].delete_one({"_id": slot_for(row), "run_id": row["execution_id"], "token": run_id})
            return
    raise HTTPException(409, "The execution lease expired.")
