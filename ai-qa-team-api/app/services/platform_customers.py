"""Customer summaries and access management for platform operators."""
from datetime import datetime, timezone

from bson import ObjectId
from fastapi import HTTPException

from app.services.account_usage_experience import usage_experience
from app.services.billing.service import scheduled_cancel_date, timestamp

PAID_PLANS = ("team", "business", "enterprise")
REVOKABLE_BILLING_STATES = (None, "unconfigured", "ended")


AI_METRICS = ("managed_ai_credits", "byok_ai_requests", "ai_gen")
RESOURCE_METRICS = ("projects", "stories", "scenarios", "testcases", "team_members")
ACCOUNT_FIELDS = (
    "name", "status", "setup_status", "owner_user_id", "billing_version", "created_at",
    "subscription.plan", "subscription.status", "subscription.entitlement_version",
    "subscription.ai_allowance_version", "subscription.ai_usage_period_start",
    "billing.status", "billing.paid_until", "billing.cancel_at", "billing.cancel_at_period_end", "billing.checkout_operation",
    "billing.subscription_id", "billing.started_at",
)
ACCOUNT_PROJECTION = {
    field: 1 for field in (
        *ACCOUNT_FIELDS,
        *(f"subscription.usage.{metric}_used" for metric in (*AI_METRICS, *RESOURCE_METRICS)),
        *(f"subscription.limits.{metric}_limit" for metric in (*AI_METRICS, *RESOURCE_METRICS)),
        *(f"subscription.limits.testcases_{tier}_limit" for tier in ("basic", "medium", "advanced")),
    )
}


def _text(value):
    return value if isinstance(value, str) else None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _metric(subscription, key):
    usage = subscription.get("usage") or {}
    limits = subscription.get("limits") or {}
    limit_key = f"{key}_limit"
    limit = limits.get(limit_key)
    if key == "testcases" and limit == 0 and subscription.get("entitlement_version") != 2:
        plan = subscription.get("plan")
        if plan == "free" and "testcases_basic_limit" in limits:
            limit = limits["testcases_basic_limit"]
        elif plan not in ("free", "team", "business"):
            tiers = [limits.get(f"testcases_{tier}_limit") for tier in ("basic", "medium", "advanced")]
            if all(_count(value) is not None for value in tiers):
                limit = sum(tiers)
    return {
        "used": _count(usage.get(f"{key}_used")),
        "limit": _count(limit),
        "unlimited": limit is None and limit_key in limits and limits[limit_key] is None,
    }


def _utc(value):
    return value.replace(tzinfo=value.tzinfo or timezone.utc) if isinstance(value, datetime) else None


def _subscription(account, activation_recorded_at):
    stored = account.get("subscription")
    if account.get("billing_version") != 1 or not isinstance(stored, dict):
        return None
    sub, experience = usage_experience(account["_id"], {
        **stored,
        "usage": stored.get("usage") if isinstance(stored.get("usage"), dict) else {},
        "limits": stored.get("limits") if isinstance(stored.get("limits"), dict) else {},
    })
    billing = account.get("billing")
    if not isinstance(billing, dict):
        billing = {}
    billing_status = _text(billing.get("status"))
    paid_until = _count(billing.get("paid_until")) or None
    cancel_at = scheduled_cancel_date(billing) if billing_status == "active" else None
    renews_at = paid_until if (sub.get("plan") in PAID_PLANS and billing_status == "active"
                              and not cancel_at and paid_until and paid_until > timestamp()) else None
    ai_metrics = AI_METRICS[:2] if sub.get("ai_allowance_version") == 1 else AI_METRICS[2:]
    return {
        "plan": _text(sub.get("plan")),
        "status": _text(sub.get("status")),
        "billing_status": billing_status,
        "paid_until": paid_until,
        "cancel_at": cancel_at,
        "renews_at": renews_at,
        "started_at": (_count(billing.get("started_at")) or None) if sub.get("plan") in PAID_PLANS else None,
        "activation_recorded_at": activation_recorded_at,
        "ai_period": experience["period"],
        "ai_usage": {metric: _metric(sub, metric) for metric in ai_metrics},
        "workspace_usage": {metric: _metric(sub, metric) for metric in RESOURCE_METRICS},
    }


async def _recorded_activations(database, accounts):
    # Receipts predate the stored provider start date. Scope the fallback to the current binding.
    pairs = []
    for account in accounts:
        billing = account.get("billing") or {}
        binding_id = billing.get("subscription_id")
        if (account.get("billing_version") == 1 and (account.get("subscription") or {}).get("plan") in PAID_PLANS
                and binding_id and not _count(billing.get("started_at"))):
            pairs.append({"account_id": account["_id"], "binding_id": binding_id})
    if not pairs:
        return {}
    rows = await database["billing_payment_receipts"].aggregate([
        {"$match": {"$or": pairs, "invoice.reason": "subscription_create", "at": {"$type": "date"}}},
        {"$group": {"_id": "$account_id", "at": {"$min": "$at"}}},
    ]).to_list(len(pairs))
    return {row["_id"]: _utc(row["at"]) for row in rows}


async def list_customers(database, *, after, limit, plan=None):
    query = {"_id": {"$gt": after}} if after else {}
    if plan:
        query.update(billing_version=1)
        query["subscription.plan"] = "free" if plan == "free" else {"$in": PAID_PLANS}
    rows = await database["customer_accounts"].find(query, ACCOUNT_PROJECTION).sort("_id", 1).limit(limit + 1).to_list(limit + 1)
    if not rows:
        return {"items": [], "next_cursor": None}

    accounts = rows[:limit]
    account_ids = [account["_id"] for account in accounts]
    owner_ids = {_id for account in accounts if (_id := account.get("owner_user_id"))}
    owner_candidates = list(owner_ids) + [ObjectId(value) for value in owner_ids if ObjectId.is_valid(value)]
    owners = await database["users"].find(
        {"_id": {"$in": owner_candidates}, "account_id": {"$in": account_ids}},
        {"account_id": 1, "name": 1, "email": 1, "onboarding.onboarding_status": 1},
    ).to_list(len(owner_candidates)) if owner_candidates else []
    by_owner = {(owner["account_id"], str(owner["_id"])): owner for owner in owners}

    counts = await database["users"].aggregate([
        {"$match": {"account_id": {"$in": account_ids}, "account_state": "ACTIVE"}},
        {"$group": {"_id": "$account_id", "count": {"$sum": 1}}},
    ]).to_list(len(accounts))
    active_users = {row["_id"]: row["count"] for row in counts}
    activations = await _recorded_activations(database, accounts)

    items = []
    for account in accounts:
        account_id = account["_id"]
        owner = by_owner.get((account_id, str(account.get("owner_user_id"))))
        billing = account.get("billing") or {}
        subscription = account.get("subscription") or {}
        items.append({
            "account_id": account_id,
            "name": _text(account.get("name")),
            "status": _text(account.get("status")),
            "created_at": _utc(account.get("created_at")),
            "setup_status": _text(account.get("setup_status")),
            "onboarding_status": _text(((owner or {}).get("onboarding") or {}).get("onboarding_status")),
            "owner": {"name": _text(owner.get("name")), "email": _text(owner.get("email"))} if owner else None,
            "active_users": active_users.get(account_id, 0),
            "can_revoke": (account.get("status") == "ACTIVE" and account.get("billing_version") == 1
                           and subscription.get("plan") == "free"
                           and billing.get("status") in REVOKABLE_BILLING_STATES and billing.get("checkout_operation") is None),
            "subscription": _subscription(account, activations.get(account_id)),
        })
    return {"items": items, "next_cursor": accounts[-1]["_id"] if len(rows) > limit else None}


async def set_customer_access(database, account_id, *, actor, revoke):
    if account_id == actor.get("account_id"):
        raise HTTPException(409, "You cannot change access to your own account.")

    accounts = database["customer_accounts"]
    previous, status = ("ACTIVE", "REVOKED") if revoke else ("REVOKED", "ACTIVE")
    query = {"_id": account_id, "status": previous}
    action = "revoked" if revoke else "restored"
    if revoke:
        # Checkout takes its lock on this same document. Keep billing and access changes atomic.
        query.update({"billing_version": 1, "subscription.plan": "free", "billing.status": {"$in": REVOKABLE_BILLING_STATES},
                      "billing.checkout_operation": None})
    result = await accounts.update_one(query, {"$set": {
        "status": status, f"access_{action}_at": datetime.now(timezone.utc),
        f"access_{action}_by": str(actor["_id"]),
    }})
    if result.matched_count:
        return {"status": status}
    account = await accounts.find_one({"_id": account_id}, {"status": 1})
    if not account:
        raise HTTPException(404, "Customer account not found.")
    if account.get("status") == status:
        return {"status": status}
    if revoke and account.get("status") == previous:
        raise HTTPException(409, "Revocation requires a Free plan with no unresolved billing activity.")
    raise HTTPException(409, "Account status changed. Refresh customers and try again.")
