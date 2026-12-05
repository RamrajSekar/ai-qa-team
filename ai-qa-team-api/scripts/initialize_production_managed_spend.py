"""Plan and apply a reviewed production Managed AI spend initialization."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opening-balances", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, help="An explicit operator .env file")
    parser.add_argument("--expected-db", help="Expected production database (or OPERATOR_EXPECTED_DB in the env file)")
    parser.add_argument("--expected-mongo-host", help="Expected Atlas SRV host (or OPERATOR_EXPECTED_MONGO_HOST in the env file)")
    parser.add_argument("--apply", action="store_true", help="Apply instead of doing a read-only dry run")
    parser.add_argument("--expected-digest", help="The digest from the reviewed dry run")
    parser.add_argument("--maintenance-confirmed", action="store_true", help="Confirm Managed AI writers are stopped")
    args = parser.parse_args()
    if args.apply and (not args.expected_digest or not args.maintenance_confirmed):
        parser.error("Apply requires the reviewed digest and confirmation that Managed AI writers are stopped.")
    return args


def load_operator_env(args):
    from dotenv import dotenv_values

    profile = args.env_file.resolve()
    if profile.name != ".env" or not profile.is_file():
        raise SystemExit("Provide the .env file in your dedicated operator directory.")
    try:
        with profile.open(encoding="utf-8-sig") as stream:
            values = dotenv_values(stream=stream, interpolate=False)
    except (OSError, UnicodeError):
        raise SystemExit("Could not read the operator .env file.") from None
    for name in (
        "APP_ENV", "MONGO_DB", "MONGO_URI", "MONGO_TLS_CA_FILE", "FEATURES__BILLING_CHECKOUT",
        "MANAGED_SPEND__CUTOVER_ID", "MANAGED_SPEND__PRICING_REVISION", "MANAGED_SPEND__RATES_VERIFIED",
        "MANAGED_SPEND__MODELS", "MANAGED_SPEND__PER_REQUEST_MICRO_USD",
        "MANAGED_SPEND__ACCOUNT_MONTHLY_MICRO_USD", "MANAGED_SPEND__PLATFORM_MONTHLY_MICRO_USD",
    ):
        if value := values.get(name):
            os.environ[name] = value
        else:
            os.environ.pop(name, None)

    args.expected_db = args.expected_db or values.get("OPERATOR_EXPECTED_DB")
    args.expected_mongo_host = args.expected_mongo_host or values.get("OPERATOR_EXPECTED_MONGO_HOST")
    # Shared API settings resolve .env relative to the working directory.
    os.chdir(profile.parent)


def check_target(args):
    problems = []
    if os.environ.get("APP_ENV", "").lower() not in {"production", "prod"}:
        problems.append("APP_ENV must be production or prod")
    if os.environ.get("MONGO_DB") != args.expected_db:
        problems.append("MONGO_DB is missing or does not match --expected-db")
    mongo_uri = os.environ.get("MONGO_URI")
    if not mongo_uri:
        problems.append("MONGO_URI is missing")
    else:
        try:
            uri = urlsplit(mongo_uri)
            if uri.scheme != "mongodb+srv" or uri.hostname != args.expected_mongo_host.lower():
                problems.append("MONGO_URI is not an SRV connection to --expected-mongo-host")
        except ValueError:
            problems.append("MONGO_URI is invalid")
    if not os.environ.get("MANAGED_SPEND__CUTOVER_ID"):
        problems.append("MANAGED_SPEND__CUTOVER_ID is missing")
    if problems:
        raise SystemExit("Production target check failed:\n- " + "\n- ".join(problems))


def bootstrap_operator():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # This operator process only uses MongoDB. The shared API settings also
    # require Redis and authentication fields, which this command never uses.
    for name, value in {
        "REDIS_HOST": "localhost", "REDIS_PORT": "6379", "REDIS_USERNAME": "unused",
        "REDIS_PASSWORD": "unused", "SESSION_SECRET_KEY": "unused", "JWT_SECRET_KEY": "unused",
    }.items():
        os.environ.setdefault(name, value)


async def run(args, opening):
    from pydantic import ValidationError
    from pymongo.errors import PyMongoError

    bootstrap_operator()
    try:
        from app.config import settings
        from app.db.connection import client, db
        from app.services.ai.ai_usage_policy import AIUsageError
        from app.services.ai.managed_spend import qualified_model
        from app.services.ai.spend_cutover import apply_cutover, plan_cutover
    except ValidationError as exc:
        fields = [".".join(map(str, issue["loc"])) for issue in exc.errors(include_input=False)]
        raise SystemExit("Invalid or missing operator settings: " + ", ".join(fields)) from None

    try:
        if settings.features.billing_checkout:
            raise SystemExit("Keep Stripe checkout disabled during spend initialization.")
        qualified_model("gpt-4o-mini", 6000)
        if any(settings.managed_spend.account_monthly_micro_usd.get(plan, 0) <= 0
                for plan in ("free", "team", "business")):
            raise SystemExit("Free, Team, and Business require positive spend limits.")
        plan = await plan_cutover(db, opening)
        initialized = plan.get("already_initialized", False)
        if args.apply:
            await apply_cutover(db, plan, args.expected_digest, maintenance_confirmed=args.maintenance_confirmed)
            digest = plan["plan_digest"]
            control = await db["ai_spend_control"].find_one({"_id": "managed", "initialized": True, "halted": False,
                "cutover_id": settings.managed_spend.cutover_id, "plan_digest": digest})
            receipt = await db["ai_spend_cutover_receipts"].find_one({"_id": digest})
            if not control or not receipt:
                raise SystemExit("Apply returned but verification was incomplete. Inspect the records before retrying.")
            for row in plan["changes"]:
                if not await db["ai_spend_budgets"].find_one(row):
                    raise SystemExit("A budget row could not be verified. Inspect the records before retrying.")
        print(json.dumps({
            "database": db.name,
            "cutover_id": settings.managed_spend.cutover_id,
            "already_initialized": initialized,
            "applied": args.apply,
            "plan_digest": plan["plan_digest"],
            "budget_rows": len(plan["changes"]),
            "platform_spent_micro_usd": None if initialized else opening["platform_spent_micro_usd"],
        }, indent=2))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except AIUsageError:
        raise SystemExit("The configured Managed AI model or platform limits did not pass validation.") from None
    except PyMongoError as exc:
        action = "Check the control record and audit receipt before retrying." if args.apply else "No apply was requested."
        raise SystemExit(f"MongoDB operation failed ({type(exc).__name__}). {action}") from None
    finally:
        client.close()


def main():
    args = arguments()
    args.opening_balances = args.opening_balances.resolve()
    if args.env_file:
        load_operator_env(args)
    if not args.expected_db or not args.expected_mongo_host:
        raise SystemExit("Provide the expected production database and Atlas SRV host.")
    check_target(args)
    try:
        opening = json.loads(args.opening_balances.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SystemExit("Could not read the opening-balance JSON file.") from None
    if not isinstance(opening, dict):
        raise SystemExit("The opening-balance file must contain a JSON object.")
    asyncio.run(run(args, opening))


if __name__ == "__main__":
    main()
