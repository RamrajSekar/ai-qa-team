"""Recent account-scoped Managed AI runs and reservations for the platform owner."""

from datetime import datetime, timezone

USAGE_FIELDS = {
    "_id": 0, "usage_id": 1, "project_id": 1, "operation_type": 1, "model": 1,
    "started_at": 1, "status": 1, "input_tokens": 1, "output_tokens": 1, "total_tokens": 1,
    "story_id": 1, "scenario_id": 1,
}
RESERVATION_FIELDS = {"state": 1, "reserved_micro_usd": 1, "actual_micro_usd": 1}


async def recent_managed_ai_runs(database, account_id: str, limit: int = 25):
    usage = await database["ai_usage_records"].find(
        {"billing_owner": account_id, "ai_mode": "MANAGED"}, USAGE_FIELDS
    ).sort(
        [("started_at", -1), ("usage_id", -1)]
    ).limit(limit).to_list(limit)
    if not usage:
        return {"items": []}

    usage_ids = [row["usage_id"] for row in usage]
    reservations = await database["ai_spend_reservations"].find(
        {"_id": {"$in": usage_ids}, "owner": account_id}, RESERVATION_FIELDS
    ).to_list(len(usage_ids))
    by_usage = {row["_id"]: {field: row.get(field) for field in RESERVATION_FIELDS} for row in reservations}
    for row in usage:
        started_at = row.get("started_at")
        if isinstance(started_at, datetime) and started_at.tzinfo is None:
            row["started_at"] = started_at.replace(tzinfo=timezone.utc)
        row["reservation"] = by_usage.get(row["usage_id"])
    return {"items": usage}
