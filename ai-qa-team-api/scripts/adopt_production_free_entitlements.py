"""Review and adopt v2 entitlements for one existing production Free account."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import re

from initialize_production_managed_spend import bootstrap_operator, check_target, load_operator_env


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--free-managed", type=int, required=True, help="Production catalog's Free Managed request limit")
    parser.add_argument("--free-byok", type=int, required=True, help="Production catalog's Free BYOK request limit")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-digest")
    parser.add_argument("--maintenance-confirmed", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"ACC_[a-f0-9]{28,32}", args.account_id):
        parser.error("Supply the exact customer account ID from the signed-in Account response.")
    if min(args.free_managed, args.free_byok) < 0:
        parser.error("Free request limits must be nonnegative.")
    if args.apply and (not args.expected_digest or not args.maintenance_confirmed):
        parser.error("Apply requires the reviewed digest and confirmation that account writers are stopped.")
    args.expected_db = None
    args.expected_mongo_host = None
    return args


async def run(args):
    from app.db.connection import client, db
    from app.services.account_entitlements import apply_entitlements, inventory_counts, plan_entitlements
    from app.services.resource_quota import fingerprint
    from pymongo.errors import PyMongoError

    identity = args.account_id
    try:
        account = await db["customer_accounts"].find_one({"_id": identity})
        if not account or account.get("subscription", {}).get("plan") != "free":
            raise SystemExit("The selected account must be on the Free plan.")
        counts = await inventory_counts(db, account)
        plan = plan_entitlements([account], {identity: "free"}, {identity: counts})
        started = await db["ai_usage_records"].count_documents({"account_id": identity, "status": "STARTED"})
        reserved = await db["resource_quota_reservations"].count_documents({
            "owner_collection": "customer_accounts", "owner_id": identity, "state": "RESERVED"})
        change = next(iter(plan["changes"]), None)
        if args.apply:
            if started or reserved or not change:
                raise SystemExit("Expected one reviewed change and no active AI work or resource reservations.")
            await apply_entitlements(db, plan, args.expected_digest, maintenance_confirmed=args.maintenance_confirmed)
            migrated = await db["customer_accounts"].find_one({"_id": identity})
            receipt = await db["account_entitlement_receipts"].find_one({"_id": fingerprint([identity, plan["plan_digest"]])})
            if not migrated or migrated.get("subscription") != change["after"] or not receipt:
                raise SystemExit("Apply returned but verification was incomplete. Inspect the account before retrying.")
        before = account["subscription"]
        print(json.dumps({"applied": args.apply, "database": db.name, "plan": before["plan"],
            "current_entitlement_version": before.get("entitlement_version"),
            "proposed_entitlement_version": change["after"]["entitlement_version"] if change else None,
            "current_limits": before.get("limits", {}), "proposed_limits": change["after"]["limits"] if change else {},
            "over_capacity": change["over_capacity"] if change else {}, "started": started, "reserved": reserved,
            "errors": plan["errors"], "plan_digest": plan["plan_digest"]}, indent=2))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except PyMongoError as error:
        action = "Inspect the account and receipt before retrying." if args.apply else "No apply was requested."
        raise SystemExit(f"MongoDB operation failed ({type(error).__name__}). {action}") from None
    finally:
        client.close()


def main():
    args = arguments()
    load_operator_env(args)
    if not args.expected_db or not args.expected_mongo_host:
        raise SystemExit("Set the expected production database and Atlas SRV host in the operator profile.")
    check_target(args)
    bootstrap_operator()
    os.environ["AI_ALLOWANCES__FREE_MANAGED"] = str(args.free_managed)
    os.environ["AI_ALLOWANCES__FREE_BYOK"] = str(args.free_byok)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
