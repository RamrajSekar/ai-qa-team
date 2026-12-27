"""Account-owned BrowserStack credentials, resolved only for an admitted run."""
import base64
import json
from secrets import token_bytes
from uuid import uuid4

from fastapi import HTTPException

from app.config import settings
from app.services.customer_accounts import CustomerAccounts
from app.services.project_browser_plan import require_available
from app.services.secrets.environment_secrets import cipher
from app.utils.project_authorization import require_project_admin


def context(account_id, revision):
    return json.dumps(["browserstack-account-v1", str(account_id), revision]).encode()


async def project_account(db, project):
    row = await db["projects"].find_one({"project_id": project}, {"account_id": 1})
    if row and row.get("account_id"):
        return await db["customer_accounts"].find_one({"_id": row["account_id"], "status": "ACTIVE"},
            {"browserstack_connection": 1})
    return None


async def connection_status(db, project, user):
    require_available()
    row, _ = await require_project_admin(project, user)
    return {"available": settings.project_automation_byo and bool(row.get("account_id")),
            "configured": bool((await project_account(db, project) or {}).get("browserstack_connection")),
            "can_manage": user.get("account_role") in ("OWNER", "ADMIN")}


async def save_connection(db, project, user, credentials):
    require_available()
    if not settings.project_automation_byo:
        raise HTTPException(404, "Customer-owned BrowserStack is unavailable.")
    row, _ = await require_project_admin(project, user)
    account = await CustomerAccounts(db).admin(user)
    if account["_id"] != row.get("account_id"):
        raise HTTPException(404, "Project not found or access denied.")
    scope = {"_id": account["_id"], "status": "ACTIVE"}
    if credentials is None:
        await db["customer_accounts"].update_one(scope, {"$unset": {"browserstack_connection": ""}})
        return
    revision = uuid4().hex
    nonce = token_bytes(12)
    raw = json.dumps({"username": credentials.username, "access_key": credentials.access_key.get_secret_value()}).encode()
    encrypted = cipher().encrypt(nonce, raw, context(account["_id"], revision))
    changed = await db["customer_accounts"].update_one(scope, {"$set": {"browserstack_connection": {
        "revision": revision, "nonce": base64.b64encode(nonce).decode(), "ciphertext": base64.b64encode(encrypted).decode(),
    }}})
    if not changed.matched_count:
        raise HTTPException(409, "Customer account changed. Reload before saving.")


async def current_connection(db, project):
    account = await project_account(db, project)
    connection = (account or {}).get("browserstack_connection")
    if not settings.project_automation_byo or not connection:
        raise HTTPException(409, "Connect BrowserStack for this account before running the case.")
    return account, connection


async def provider_credentials(db, project, revision):
    account, connection = await current_connection(db, project)
    if revision != connection["revision"]:
        raise HTTPException(409, "The BrowserStack connection changed. Create a new execution.")
    try:
        raw = cipher().decrypt(base64.b64decode(connection["nonce"]), base64.b64decode(connection["ciphertext"]),
                               context(account["_id"], revision))
        return json.loads(raw)
    except Exception:
        raise HTTPException(409, "The BrowserStack credentials could not be opened.") from None
