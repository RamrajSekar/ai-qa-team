"""Coordinate a customer deletion window and record reviewed legacy ownership."""
import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from pymongo.uri_parser import parse_uri

from app.config import settings
from app.db.connection import db
from app.services.customer_deletion import remember_project_owner
from app.services.customer_deletion_fence import FENCE_ID, fence_collection, maintenance_status
from app.services.resource_quota import ResourceQuota


async def reconcile(mapping):
    if not isinstance(mapping, dict) or not mapping or any(
        not isinstance(project, str) or not project or not isinstance(account, str) or not account.startswith("ACC_")
        for project, account in mapping.items()
    ):
        raise SystemExit("Supply a JSON object mapping verified project IDs to customer account IDs.")

    async def apply(session):
        locked = await fence_collection(db).update_one({"_id": FENCE_ID, "mode": "paused", "admitted": []},
                                                       {"$inc": {"revision": 1}}, session=session)
        if not locked.matched_count:
            raise HTTPException(409, "Pause and drain writers before reconciling ownership.")
        for project_id, account_id in mapping.items():
            project = await db["projects"].find_one({"project_id": project_id}, {"account_id": 1}, session=session)
            if project and project.get("account_id") != account_id:
                raise HTTPException(409, "The mapping conflicts with a current project. Use account adoption to fix it first.")
            if not await db["customer_accounts"].find_one({"_id": account_id}, {"_id": 1}, session=session):
                raise HTTPException(409, "The mapping references a missing customer account.")
            await remember_project_owner(db, project_id, account_id, source="reviewed_legacy_mapping", session=session)

    await ResourceQuota(db).transaction(apply)


async def main(args):
    if settings.mongo_uri.startswith("mongodb+srv://"):
        hosts = {urlsplit(settings.mongo_uri).hostname}
    else:
        hosts = {host.lower() for host, _ in parse_uri(settings.mongo_uri)["nodelist"]}
    if settings.mongo_db != args.expected_db or args.expected_host.lower() not in hosts:
        raise SystemExit("Database or MongoDB host does not match the explicit target.")
    if args.action != "status" and not settings.features.platform_customer_deletion:
        raise SystemExit("Enable the maintenance feature in the operator configuration first.")
    fence = fence_collection(db)
    query = {"_id": FENCE_ID}
    if args.action == "initialize":
        await fence.update_one(query, {"$setOnInsert": {"mode": "open", "admitted": [], "revision": 0}}, upsert=True)
    elif args.action == "drain":
        result = await fence.update_one({**query, "mode": "open"}, {"$set": {"mode": "draining", "window": uuid4().hex}})
        if not result.matched_count:
            raise SystemExit("The maintenance fence is already closed or is uninitialized.")
    elif args.action == "pause":
        result = await fence.update_one({**query, "mode": "draining", "admitted": []}, {"$set": {"mode": "paused"}})
        if not result.matched_count:
            raise SystemExit("The fence is not draining or requests are still in flight. Check status.")
    elif args.action == "resume":
        result = await fence.update_one({**query, "mode": {"$in": ["draining", "paused"]}, "admitted": []},
                                        {"$set": {"mode": "open"}, "$unset": {"window": ""}})
        if not result.matched_count:
            raise SystemExit("The fence cannot be resumed in its current state.")
    elif args.action == "map":
        await reconcile(json.loads(args.mapping.read_text(encoding="utf-8")))
    print(json.dumps(await maintenance_status(db)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("initialize", "status", "drain", "pause", "resume", "map"))
    parser.add_argument("--expected-db", required=True)
    parser.add_argument("--expected-host", required=True)
    parser.add_argument("--writers-coordinated", action="store_true")
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--ownership-reviewed", action="store_true")
    arguments = parser.parse_args()
    if arguments.action == "drain" and not arguments.writers_coordinated:
        parser.error("Drain requires confirmation that all API instances participate and out-of-band writers are stopped.")
    if arguments.action == "map" and not (arguments.mapping and arguments.ownership_reviewed):
        parser.error("Map requires reviewed ownership evidence and its mapping file.")
    try:
        asyncio.run(main(arguments))
    except HTTPException as exc:
        raise SystemExit(exc.detail) from None
