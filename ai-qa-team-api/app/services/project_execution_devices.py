"""Project environment device pairing and execution discovery."""
from datetime import timedelta
from hashlib import sha256
import hmac
import re
from secrets import token_urlsafe
from uuid import uuid4

from fastapi import HTTPException

from app.config import settings
from app.services.project_browser_plan import POLICY, require_available
from app.utils.project_authorization import require_project_admin, user_id


DEVICE_LIFETIME = timedelta(days=30)
RENEWAL_WINDOW = timedelta(days=7)


def online(device, now):
    return bool(device and device.get("last_seen") and device["expires_at"].replace(tzinfo=now.tzinfo) > now
                and device["last_seen"].replace(tzinfo=now.tzinfo) > now - timedelta(seconds=30))


async def configure(db, project, env_id, user, *, action):
    from app.services.automated_executions import utcnow

    require_available()
    await require_project_admin(project, user)
    scope = {"project_id": project, "env_id": env_id}
    environment = await db["environments"].find_one(scope, {"execution_device": 1})
    if not environment:
        raise HTTPException(404, "Environment not found in this project.")
    if action != "status" and not settings.project_automation_byo:
        raise HTTPException(404, "Device execution is unavailable.")
    device = environment.get("execution_device")
    if action == "revoke":
        await db["environments"].update_one(scope, {"$unset": {"execution_device": ""}})
        return {"paired": False}
    if action == "pair":
        token = token_urlsafe(32)
        device_id = uuid4().hex
        owner = user_id(user)
        if not owner:
            raise HTTPException(403, "An account identity is required.")
        updated = await db["environments"].update_one({**scope, "execution_device": {"$exists": False}},
            {"$set": {"execution_device": {
                "id": device_id, "hash": sha256(token.encode()).hexdigest(), "owner": owner,
                "expires_at": utcnow() + DEVICE_LIFETIME,
            }}})
        if not updated.matched_count:
            raise HTTPException(409, "Revoke the existing device before pairing another.")
        return {"paired": True, "token": f"{device_id}.{token}"}
    return {"available": settings.project_automation_byo, "paired": bool(device),
            "online": online(device, utcnow())}


async def authenticate(db, project, env_id, authorization):
    from app.services.automated_executions import utcnow

    require_available()
    if not settings.project_automation_byo:
        raise HTTPException(404, "Device execution is unavailable.")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not re.fullmatch(r"[a-f0-9]{32}\.[A-Za-z0-9_-]{43}", token):
        raise HTTPException(401, "Invalid device identity.")
    device_id, secret = token.split(".")
    now = utcnow()
    scope = {"project_id": project, "env_id": env_id, "execution_device.id": device_id,
             "execution_device.expires_at": {"$gt": now}}
    env = await db["environments"].find_one(scope, {"execution_device": 1})
    if not env or not hmac.compare_digest(env["execution_device"]["hash"], sha256(secret.encode()).hexdigest()):
        raise HTTPException(401, "Invalid device identity.")
    device = env["execution_device"]
    fields = {"execution_device.last_seen": now}
    if device["expires_at"].replace(tzinfo=now.tzinfo) <= now + RENEWAL_WINDOW:
        owner = await db["project_memberships"].find_one(
            {"project_id": project, "user_id": device["owner"], "role": "ADMIN", "status": "ACTIVE"}, {"_id": 1})
        if not owner:
            raise HTTPException(403, "A current project administrator must pair this device.")
        fields["execution_device.expires_at"] = now + DEVICE_LIFETIME
    updated = await db["environments"].update_one(scope, {"$set": fields})
    if not updated.matched_count:
        raise HTTPException(401, "Invalid device identity.")
    return device


def scope_for(project, env_id, device):
    return {"project_id": project, "schema_version": POLICY, "manifest.browser": "device",
            "manifest.environment.env_id": env_id, "device_dispatch": device["id"], "dispatch_requested_by": device["owner"]}
