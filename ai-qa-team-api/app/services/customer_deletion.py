"""Reviewed customer erasure for Mongo-owned data during a drained maintenance window."""
from datetime import datetime, timezone

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from app.services.customer_deletion_fence import FENCE, FENCE_ID
from app.services.platform_customers import REVOKABLE_BILLING_STATES
from app.services.resource_quota import ResourceQuota, fingerprint
from app.utils import redis_client as session_cache


PROJECT_HISTORY = "project_ownership_history"
RECEIPTS = "customer_deletion_receipts"
PROJECT_DATA = {
    name: ("project_id",) for name in (
        "ai_configurations", "approved_staging_bindings", "approved_visual_tests", "discovered_tests",
        "encrypted_secrets", "environments", "jira_connections", "jira_import_previews", "jira_oauth_flows",
        "jira_oauth_grants", "knowledge_ask_requests", "knowledge_training_reviews", "manual_test_executions",
        "manual_test_snapshots",
        "product_knowledge_sources", "project_memberships", "recordings", "repositories", "requirement_contexts",
        "scenario_coverage_links", "scenarios", "stories", "story_analyses", "test_attempt_bugs", "test_bug_proposals",
        "test_design_documents", "test_results", "testcases", "visual_test_spec_versions", "visual_workflow_versions",
    )
}
PROJECT_DATA["product_knowledge_versions"] = ("project_id", "scope_project_id")
EXTERNAL_DATA = (
    "approved_visual_runs", "approved_workflow_runs", "orangehrm_automation_runs", "executions", "knowledge_ingestion_jobs",
    "visual_batch_checks", "visual_batches", "visual_lab_runs",
)
ACCOUNT_DATA = ("account_invitations", "account_usage_notice_dismissals", "ai_usage_records", "users")
RETAINED = {
    "account_entitlement_receipts", "ai_spend_budgets", "ai_spend_control", "ai_spend_cutover_receipts",
    "ai_spend_reconciliations", "ai_spend_reservations", "billing_account_customers", "billing_checkout_operations",
    "billing_customer_owners", "billing_event_fences", "billing_invoice_reviews", "billing_payment_receipts",
    "billing_plan_upgrades", "billing_state_receipts", "billing_subscription_stops", "billing_subscriptions",
    "counters", "prompt_definitions", RECEIPTS, FENCE,
}
COORDINATION = ("approved_visual_execution_slots", "visual_batch_dispatch", "visual_lab_locks")
EXTRA_DATA = ("projects", PROJECT_HISTORY, "auth_email_challenges", "resource_quota_reservations")
KNOWN_COLLECTIONS = set(PROJECT_DATA) | set(EXTERNAL_DATA) | set(ACCOUNT_DATA) | RETAINED | set(COORDINATION) | set(EXTRA_DATA) | {"customer_accounts"}
MAX_ROWS = 10_000


def blocked(detail):
    raise HTTPException(409, detail)


async def remember_project_owner(database, project_id, account_id, *, source, session=None):
    if not account_id:
        return
    try:
        await database[PROJECT_HISTORY].update_one({"_id": project_id, "account_id": account_id}, {
            "$setOnInsert": {"source": source, "recorded_at": datetime.now(timezone.utc)},
        }, upsert=True, session=session)
    except DuplicateKeyError:
        blocked("Project ownership conflicts with the saved account mapping.")


def _project_query(fields, project_ids):
    return {"$or": [{field: {"$in": project_ids}} for field in fields]}


async def _ownership(database, session):
    owners = {}
    # Legacy account ids absent from the project document require explicit evidence.
    for collection, id_field in (("projects", "project_id"), (PROJECT_HISTORY, "_id")):
        async for row in database[collection].find({}, {id_field: 1, "account_id": 1}, session=session):
            project_id, account_id = row.get(id_field), row.get("account_id")
            if not isinstance(project_id, str) or not project_id or not isinstance(account_id, str) or not account_id:
                blocked("Project ownership must be reconciled before account deletion.")
            if owners.setdefault(project_id, account_id) != account_id:
                blocked("Project ownership is inconsistent across current and deleted projects.")
    return owners


async def _plan(database, account_id, actor, fence, session=None):
    if account_id == actor.get("account_id"):
        blocked("You cannot delete your own account.")
    if not fence or fence.get("mode") != "paused" or fence.get("admitted") != []:
        blocked("Pause and drain account writes before reviewing a deletion.")
    account = await database["customer_accounts"].find_one({"_id": account_id}, session=session)
    if not account:
        raise HTTPException(404, "Customer account not found.")
    billing = account.get("billing") or {}
    if (account.get("status") != "REVOKED" or account.get("billing_version") != 1
            or (account.get("subscription") or {}).get("plan") != "free"
            or billing.get("status") not in REVOKABLE_BILLING_STATES or billing.get("checkout_operation") is not None):
        blocked("Deletion requires a revoked Free account with no unresolved billing activity.")

    # Enumerate collections outside the transaction. Core writers are fenced and the apply path
    # repeats the ownership and exact record inventory under a snapshot transaction.
    if session is None:
        for name in await database.list_collection_names():
            if name not in KNOWN_COLLECTIONS and not name.startswith("system.") and await database[name].find_one({}, {"_id": 1}):
                blocked("The database contains records outside the supported deletion inventory.")

    owners = await _ownership(database, session)
    project_ids = sorted(project for project, owner in owners.items() if owner == account_id)
    for name, fields in {**PROJECT_DATA, **{name: ("project_id",) for name in EXTERNAL_DATA},
                         "ai_usage_records": ("project_id",), "resource_quota_reservations": ("project_id",)}.items():
        for field in fields:
            references = await database[name].distinct(field, {field: {"$type": "string"}}, session=session)
            if any(reference not in owners for reference in references):
                blocked("Some project records are missing a verified account mapping.")
        if name in PROJECT_DATA or name in EXTERNAL_DATA:
            if await database[name].find_one({"$nor": [{field: {"$type": "string"}} for field in fields]}, {"_id": 1}, session=session):
                blocked("Some project records have no usable project reference.")
        if name in EXTERNAL_DATA:
            related = {"$or": [{"project_id": {"$in": project_ids}}, {"account_id": account_id}]}
            if await database[name].find_one(related, {"_id": 1}, session=session):
                blocked("This account has execution or uploaded artifacts that require storage cleanup first.")

    users = await database["users"].find({"account_id": account_id}, {"email": 1, "platform_role": 1}, session=session).limit(MAX_ROWS + 1).to_list(MAX_ROWS + 1)
    if len(users) > MAX_ROWS:
        blocked("This account exceeds the maintenance deletion batch size.")
    if any(user.get("platform_role") in ("ADMIN", "OWNER") for user in users):
        blocked("Accounts containing platform administrators require separate access review.")
    emails = sorted({user["email"] for user in users if isinstance(user.get("email"), str)})
    if (len(emails) != len(users) or any(not email or email != email.strip().lower() for email in emails)
            or await database["users"].find_one({"email": {"$in": emails}, "account_id": {"$ne": account_id}}, {"_id": 1}, session=session)):
        blocked("Customer identities must be reconciled before deleting this account.")
    if await database["project_memberships"].find_one({"email": {"$in": emails}, "project_id": {"$nin": project_ids}}, {"_id": 1}, session=session):
        blocked("A member has a project reference outside this account. Reconcile it first.")
    if await database["ai_usage_records"].find_one({"account_id": account_id, "status": "started"}, {"_id": 1}, session=session):
        blocked("This account still has AI work that must be reconciled.")
    if await database["ai_spend_reservations"].find_one({"owner": account_id, "state": {"$in": ["RESERVED", "SUBMITTED", "UNKNOWN"]}}, {"_id": 1}, session=session):
        blocked("This account still has Managed AI reservations that must be reconciled.")
    if await database["account_invitations"].find_one({"account_id": account_id, "status": "CLAIMED"}, {"_id": 1}, session=session):
        blocked("This account still has an invitation being accepted.")

    queries = {name: {"$or": [*_project_query(fields, project_ids)["$or"], {"account_id": account_id}]}
               for name, fields in PROJECT_DATA.items()}
    queries.update({name: {"account_id": account_id} for name in ACCOUNT_DATA})
    queries["ai_usage_records"] = {"$or": [{"account_id": account_id}, {"project_id": {"$in": project_ids}}]}
    queries["resource_quota_reservations"] = {"$or": [{"owner_collection": "customer_accounts", "owner_id": account_id},
                                                      {"project_id": {"$in": project_ids}}]}
    queries["projects"] = {"account_id": account_id}
    queries[PROJECT_HISTORY] = {"account_id": account_id}
    invite_ids = await database["account_invitations"].distinct("invitation_id", {"account_id": account_id}, session=session)
    queries["auth_email_challenges"] = {"$or": [{"email": {"$in": emails}}, {"details.invitation_id": {"$in": invite_ids}}]}
    queries["customer_accounts"] = {"_id": account_id}
    records = {}
    total = 0
    for name, query in queries.items():
        fields = PROJECT_DATA.get(name, ("project_id",))
        projection = {"account_id": 1, **dict.fromkeys(fields, 1)}
        rows = await database[name].find(query, projection, session=session).limit(MAX_ROWS - total + 1).to_list(MAX_ROWS - total + 1)
        if name in PROJECT_DATA or name in ("ai_usage_records", "resource_quota_reservations"):
            if any(row.get("account_id") not in (None, account_id) for row in rows):
                blocked("A project record names a different account. Reconcile ownership first.")
            if any(row.get(field) is not None and (not isinstance(row[field], str) or owners.get(row[field]) != account_id)
                   for row in rows for field in fields):
                blocked("A record references a project outside this account. Reconcile ownership first.")
        total += len(rows)
        if total > MAX_ROWS:
            blocked("This account exceeds the maintenance deletion batch size.")
        if rows:
            records[name] = [row["_id"] for row in rows]
    digest = fingerprint([fence["window"], account_id, {name: sorted((type(value).__name__, str(value)) for value in ids)
                                                       for name, ids in records.items()}])
    return {"digest": digest, "counts": {name: len(ids) for name, ids in records.items()}}, records, emails


async def review_customer_deletion(database, account_id, actor):
    fence = await database[FENCE].find_one({"_id": FENCE_ID})
    public, _, _ = await _plan(database, account_id, actor, fence)
    return public


async def erase_customer(database, account_id, actor, digest):
    fence = await database[FENCE].find_one({"_id": FENCE_ID})
    public, _, _ = await _plan(database, account_id, actor, fence)
    if public["digest"] != digest:
        blocked("The record inventory changed. Review the deletion again.")

    async def apply(session):
        locked = await database[FENCE].update_one({"_id": FENCE_ID, "mode": "paused", "window": fence["window"], "admitted": []},
                                                   {"$inc": {"revision": 1}}, session=session)
        if not locked.matched_count:
            blocked("The maintenance window changed. Review the deletion again.")
        reviewed, records, emails = await _plan(database, account_id, actor, fence, session)
        if reviewed["digest"] != digest:
            blocked("The record inventory changed. Review the deletion again.")
        # Idempotent invalidation while resume is locked. No identity can be recreated yet.
        if emails:
            if isinstance(session_cache.redis_client, session_cache.LocalCache):
                raise HTTPException(503, "Shared session storage must be available before deleting an account.")
            try:
                await run_in_threadpool(session_cache.redis_client.delete, *(f"refresh:{email}" for email in emails))
            except RedisError:
                raise HTTPException(503, "Session invalidation could not be confirmed.") from None
        for collection, ids in records.items():
            deleted = await database[collection].delete_many({"_id": {"$in": ids}}, session=session)
            if deleted.deleted_count != len(ids):
                blocked("The record inventory changed during deletion.")
        await database[RECEIPTS].insert_one({"_id": account_id, "actor_id": str(actor["_id"]), "digest": digest,
                                            "counts": reviewed["counts"], "at": datetime.now(timezone.utc)}, session=session)
        return {"deleted": True, "counts": reviewed["counts"]}

    return await ResourceQuota(database).transaction(apply)
