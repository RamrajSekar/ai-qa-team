"""Expiring, one-time links and delivery limits for email authentication."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import secrets

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.services.invitation_email import send_message

logger = logging.getLogger(__name__)
COLLECTION = "auth_email_challenges"
LINK_LIFETIME = timedelta(minutes=30)
SEND_COOLDOWN = timedelta(minutes=1)
INVALID_LINK = "This link is invalid, expired, or already used. Request a new email."


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def selector(value: str) -> str:
    return hmac.digest(settings.jwt_secret_key.encode(), value.encode(), "sha256").hex()


async def limit_delivery_requests(db, purpose: str, address: str):
    now = datetime.now(timezone.utc)
    slot = int(now.timestamp()) // 60
    key = f"limit:{purpose}:{slot}:{selector(address)}"
    row = await db[COLLECTION].find_one_and_update(
        {"_id": key}, {"$inc": {"count": 1}, "$setOnInsert": {"expires_at": now + SEND_COOLDOWN}},
        upsert=True, return_document=ReturnDocument.AFTER,
    )
    if row["count"] > 20:
        raise HTTPException(429, "Too many requests. Please try again in a minute.")


async def issue_link(db, purpose: str, email: str, **details) -> str | None:
    now = datetime.now(timezone.utc)
    identity = selector(f"{purpose}:{email}")
    secret = secrets.token_urlsafe(32)
    try:
        await db[COLLECTION].update_one(
            {"_id": identity, "next_send_at": {"$not": {"$gt": now}}},
            {"$set": {"email": email, "purpose": purpose, "token_digest": digest(secret),
                      "expires_at": now + LINK_LIFETIME, "next_send_at": now + SEND_COOLDOWN,
                      "details": details},
             "$unset": {"consumed_at": ""}},
            upsert=True,
        )
    except DuplicateKeyError:
        # An existing row already holds this address's send window.
        return None
    return f"{identity}.{secret}"


async def consume_link(db, purpose: str, token: str) -> dict:
    identity, separator, secret = token.partition(".")
    if not separator or len(identity) != 64 or len(secret) != 43:
        raise HTTPException(400, INVALID_LINK)
    now = datetime.now(timezone.utc)
    row = await db[COLLECTION].find_one_and_update(
        {"_id": identity, "purpose": purpose, "token_digest": digest(secret),
         "expires_at": {"$gt": now}, "consumed_at": {"$exists": False}},
        {"$set": {"consumed_at": now}},
    )
    if not row:
        raise HTTPException(400, INVALID_LINK)
    return row


async def deliver_link(email: str, purpose: str, token: str):
    signup = purpose == "signup"
    page = "verify" if signup else "reset"
    subject = "Verify your AI QA Team email" if signup else "Reset your AI QA Team password"
    instruction = "Verify your email and choose a password" if signup else "Choose a new password"
    link = f"{settings.frontend_url.rstrip('/')}/auth/{page}#token={token}"
    body = f"{instruction} using this link within 30 minutes:\n{link}\n\nIf you did not request this, you can ignore this email."
    try:
        await asyncio.to_thread(send_message, email, subject, body)
    except Exception:
        logger.warning("Authentication email delivery failed (%s).", purpose)
