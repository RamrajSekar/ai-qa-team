"""Read-only account summaries for platform administrators."""
from bson import ObjectId

from app.services.account_usage_experience import usage_experience
from app.services.billing.service import scheduled_cancel_date


AI_METRICS = ("managed_ai_credits", "byok_ai_requests", "ai_gen")
RESOURCE_METRICS = ("projects", "stories", "scenarios", "testcases", "team_members")
ACCOUNT_FIELDS = (
    "name", "status", "setup_status", "owner_user_id", "billing_version",
    "subscription.plan", "subscription.status", "subscription.entitlement_version",
    "subscription.ai_allowance_version", "subscription.ai_usage_period_start",
    "billing.status", "billing.paid_until", "billing.cancel_at", "billing.cancel_at_period_end",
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


def _subscription(account):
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
    ai_metrics = AI_METRICS[:2] if sub.get("ai_allowance_version") == 1 else AI_METRICS[2:]
    return {
        "plan": _text(sub.get("plan")),
        "status": _text(sub.get("status")),
        "billing_status": billing_status,
        "paid_until": _count(billing.get("paid_until")) or None,
        "cancel_at": scheduled_cancel_date(billing) if billing_status == "active" else None,
        "ai_period": experience["period"],
        "ai_usage": {metric: _metric(sub, metric) for metric in ai_metrics},
        "workspace_usage": {metric: _metric(sub, metric) for metric in RESOURCE_METRICS},
    }


async def list_customers(database, *, after, limit):
    query = {"_id": {"$gt": after}} if after else {}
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

    items = []
    for account in accounts:
        account_id = account["_id"]
        owner = by_owner.get((account_id, str(account.get("owner_user_id"))))
        items.append({
            "account_id": account_id,
            "name": _text(account.get("name")),
            "status": _text(account.get("status")),
            "setup_status": _text(account.get("setup_status")),
            "onboarding_status": _text(((owner or {}).get("onboarding") or {}).get("onboarding_status")),
            "owner": {"name": _text(owner.get("name")), "email": _text(owner.get("email"))} if owner else None,
            "active_users": active_users.get(account_id, 0),
            "subscription": _subscription(account),
        })
    return {"items": items, "next_cursor": accounts[-1]["_id"] if len(rows) > limit else None}
