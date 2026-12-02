import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient

with patch.dict(os.environ, {
    "MONGO_URI": "mongodb://127.0.0.1:27017", "MONGO_DB": "revenue_route_fixtures",
    "REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379", "REDIS_USERNAME": "unused", "REDIS_PASSWORD": "unused",
    "SESSION_SECRET_KEY": "fixture-only", "JWT_SECRET_KEY": "fixture-only",
}):
    from app.routes import platform_admin_routes
    from app.services import platform_revenue
    from app.utils.auth_dependency import get_current_user


class PlatformRevenueRouteTests(unittest.TestCase):
    def test_revenue_is_owner_only_and_validates_mode(self):
        app = FastAPI()
        app.include_router(platform_admin_routes.router)
        client = TestClient(app)
        url = "/platform-admin/revenue"
        summary = AsyncMock(return_value={"mode": "sandbox", "currency": "usd", "mrr_cents": 4900,
                                        "arr_cents": 58800, "paying_accounts": 1})
        with patch.object(platform_admin_routes, "revenue_summary", summary):
            self.assertEqual(client.get(url).status_code, 401)
            app.dependency_overrides[get_current_user] = lambda: {"platform_role": "ADMIN"}
            self.assertEqual(client.get(url + "?mode=sandbox").status_code, 403)
            summary.assert_not_awaited()
            app.dependency_overrides[get_current_user] = lambda: {"platform_role": "OWNER"}
            self.assertEqual(client.get(url + "?mode=all").status_code, 422)
            summary.assert_not_awaited()
            self.assertEqual(client.get(url).status_code, 200)
            summary.assert_awaited_once_with(platform_admin_routes.db, "live")
            response = client.get(url + "?mode=sandbox")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            self.assertEqual(response.json()["mrr_cents"], 4900)
            summary.assert_awaited_with(platform_admin_routes.db, "sandbox")


MONGO_URI = os.getenv("PLATFORM_REVENUE_TEST_MONGO_URI")


@unittest.skipUnless(MONGO_URI, "Requires disposable loopback MongoDB")
class PlatformRevenueMongoTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def fixture(self):
        url = urlsplit(MONGO_URI)
        self.assertEqual(url.scheme, "mongodb")
        self.assertIn(url.hostname, ("127.0.0.1", "localhost"))
        client = AsyncIOMotorClient(MONGO_URI, serverSelectionTimeoutMS=3000)
        name = "platform_revenue_fixture_" + uuid4().hex
        try:
            yield client[name]
        finally:
            await client.drop_database(name)
            client.close()

    async def test_modes_use_current_bound_prices_and_paid_coverage(self):
        now = 1_800_000_000
        async with self.fixture() as db:
            async def subscription(identity, *, live=True, plan="team", amount=4900,
                                   status="active", paid_until=now + 100, cancel_at=None, binding=None):
                await db["customer_accounts"].insert_one({"_id": identity, "status": "ACTIVE", "billing_version": 1,
                    "subscription": {"plan": plan}, "billing": {"provider": "stripe", "livemode": live, "status": status,
                      "subscription_id": identity, "paid_until": paid_until, "cancel_at": cancel_at}})
                await db["billing_subscriptions"].insert_one({"_id": identity, "account_id": identity, "plan": plan,
                    "provider": "stripe", "livemode": live, "monthly_cents": amount, **(binding or {})})

            with patch.object(platform_revenue, "timestamp", return_value=now):
                self.assertEqual(await platform_revenue.revenue_summary(db, "live"), {"mode": "live", "currency": "usd",
                    "mrr_cents": 0, "arr_cents": 0, "paying_accounts": 0})
                await subscription("team")
                await subscription("business", plan="business", amount=14900, cancel_at=now + 30)
                await subscription("sandbox", live=False, plan="business", amount=13900)
                await subscription("ended", status="ended")
                await subscription("expired", paid_until=now)
                await subscription("canceled", cancel_at=now)
                await subscription("review", status="review_required")
                await subscription("past-due", status="past_due")
                await subscription("free", plan="free")
                await subscription("foreign-binding", binding={"account_id": "team"})
                await subscription("wrong-mode", binding={"livemode": False})
                await subscription("wrong-plan", binding={"plan": "business"})
                await subscription("wrong-amount", amount=49.99)
                await db["billing_subscriptions"].insert_one({"_id": "old-binding", "account_id": "business", "plan": "team",
                    "provider": "stripe", "livemode": True, "monthly_cents": 4900})

                self.assertEqual(await platform_revenue.revenue_summary(db, "live"), {"mode": "live", "currency": "usd",
                    "mrr_cents": 19800, "arr_cents": 237600, "paying_accounts": 2})
                self.assertEqual(await platform_revenue.revenue_summary(db, "sandbox"), {"mode": "sandbox", "currency": "usd",
                    "mrr_cents": 13900, "arr_cents": 166800, "paying_accounts": 1})
