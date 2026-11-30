"""Temporary setup action for the isolated billing Preview deployment."""
from datetime import datetime, timezone
from hmac import compare_digest
import os

from fastapi import APIRouter, Header, HTTPException

from app.config import settings
from app.db.connection import db
from app.services.ai.spend_cutover import apply_cutover, plan_cutover

router = APIRouter(include_in_schema=False)
CUTOVER_ID = "team-checkout-preview-v1"


@router.post("/internal/preview-billing/initialize")
async def initialize_preview_billing(x_billing_preview_setup: str = Header(default="")):
    token = os.environ.get("BILLING_PREVIEW_SETUP_TOKEN", "")
    if os.environ.get("VERCEL_ENV") != "preview" or db.name != "ai_qa_billing_preview":
        raise HTTPException(404)
    if not token or not compare_digest(token.encode(), x_billing_preview_setup.encode()):
        raise HTTPException(403, "Preview setup authorization was not accepted.")
    if int(os.environ.get("BILLING_PREVIEW_SETUP_EXPIRES", "0")) <= datetime.now(timezone.utc).timestamp():
        raise HTTPException(403, "Preview setup authorization expired.")
    requirements = {
        "test database": settings.mongo_db == "ai_qa_billing_preview",
        "sandbox billing": settings.billing.mode == "test",
        "checkout off during setup": not settings.features.billing_checkout,
        "spend guard on": settings.features.managed_spend_guard,
        "managed provider disabled": not settings.openai_api_key,
        "preview cutover ID": settings.managed_spend.cutover_id == CUTOVER_ID,
    }
    missing = [name for name, met in requirements.items() if not met]
    if missing:
        raise HTTPException(409, "Missing Preview prerequisites: " + ", ".join(missing))

    current = await db["ai_spend_control"].find_one({"_id": "managed"})
    if current:
        if (current.get("initialized") is True and current.get("halted") is False
                and current.get("cutover_id") == CUTOVER_ID):
            return {"initialized": True, "existing": True}
        raise HTTPException(409, "The Preview spend policy needs review.")

    for collection in ("ai_usage_records", "ai_spend_reservations", "ai_spend_budgets"):
        if await db[collection].find_one({}, {"_id": 1}):
            raise HTTPException(409, "The Preview spend ledger must be empty.")

    opening = {
        "period": datetime.now(timezone.utc).strftime("%Y-%m"),
        "currency": "USD",
        "provider_report_reference": "Isolated billing Preview with no configured Managed API key or prior usage",
        "accounts": {},
        "platform_spent_micro_usd": 0,
    }
    try:
        plan = await plan_cutover(db, opening)
        await apply_cutover(db, plan, plan["plan_digest"], maintenance_confirmed=True)
    except ValueError:
        raise HTTPException(409, "The Preview spend ledger needs review.") from None
    return {"initialized": True, "existing": False}
