"""Current recurring revenue from verified, account-bound Stripe prices."""
from typing import Literal

from app.services.billing.service import timestamp


RevenueMode = Literal["live", "sandbox"]


async def revenue_summary(database, mode: RevenueMode):
    now = timestamp()
    live = mode == "live"
    rows = await database["customer_accounts"].aggregate([
        {"$match": {
            "status": "ACTIVE",
            "billing_version": 1,
            "subscription.plan": {"$in": ["team", "business"]},
            "billing.provider": "stripe",
            "billing.status": "active",
            "billing.livemode": live,
            "billing.paid_until": {"$gt": now},
            "$or": [{"billing.cancel_at": None}, {"billing.cancel_at": {"$gt": now}}],
        }},
        {"$lookup": {
            "from": "billing_subscriptions",
            "localField": "billing.subscription_id",
            "foreignField": "_id",
            "as": "binding",
        }},
        {"$unwind": "$binding"},
        {"$match": {
            "binding.provider": "stripe",
            "binding.livemode": live,
            "binding.monthly_cents": {"$type": ["int", "long"], "$gt": 0},
            "$expr": {"$and": [
                {"$eq": ["$binding.account_id", "$_id"]},
                {"$eq": ["$binding.plan", "$subscription.plan"]},
            ]},
        }},
        {"$group": {"_id": None, "mrr_cents": {"$sum": "$binding.monthly_cents"}, "paying_accounts": {"$sum": 1}}},
    ]).to_list(1)
    totals = rows[0] if rows else {"mrr_cents": 0, "paying_accounts": 0}
    return {
        "mode": mode,
        "currency": "usd",
        "mrr_cents": totals["mrr_cents"],
        "arr_cents": totals["mrr_cents"] * 12,
        "paying_accounts": totals["paying_accounts"],
    }
