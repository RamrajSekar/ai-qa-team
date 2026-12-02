import os
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock, patch

from bson import ObjectId
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

with patch.dict(os.environ, {
    "MONGO_URI": "mongodb://localhost:27017", "MONGO_DB": "platform_customer_tests",
    "REDIS_HOST": "localhost", "REDIS_PORT": "6379", "REDIS_USERNAME": "test",
    "REDIS_PASSWORD": "test", "SESSION_SECRET_KEY": "test", "JWT_SECRET_KEY": "test",
}):
    from app.routes import platform_admin_routes
    from app.services.platform_customers import list_customers, set_customer_access
    from app.utils.auth_dependency import get_current_user


class PlatformCustomerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(platform_admin_routes.router)
        self.client = TestClient(self.app)

    def test_only_platform_roles_can_access_customer_data(self):
        self.assertEqual(self.client.get("/platform-admin/customers").status_code, 401)
        service = AsyncMock(return_value={"items": [], "next_cursor": None})
        with patch.object(platform_admin_routes, "list_customers", service):
            self.app.dependency_overrides[get_current_user] = lambda: {"platform_role": "NONE", "account_role": "OWNER", "role": "admin"}
            self.assertEqual(self.client.get("/platform-admin/customers").status_code, 403)
            service.assert_not_awaited()
            for role in ("OWNER", "ADMIN"):
                self.app.dependency_overrides[get_current_user] = lambda: {"platform_role": role}
                response = self.client.get("/platform-admin/customers?after=ACC_1&limit=3&plan=paid")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["Cache-Control"], "private, no-store")
                service.assert_awaited_with(platform_admin_routes.db, after="ACC_1", limit=3, plan="paid")
            self.assertEqual(self.client.get("/platform-admin/customers?limit=51").status_code, 422)

    def test_only_platform_owner_can_change_access(self):
        url = "/platform-admin/customers/ACC_1/access/revoke"
        service = AsyncMock(return_value={"status": "REVOKED"})
        with patch.object(platform_admin_routes, "set_customer_access", service):
            self.app.dependency_overrides[get_current_user] = lambda: {"platform_role": "ADMIN"}
            self.assertEqual(self.client.patch(url).status_code, 403)
            service.assert_not_awaited()
            owner = {"platform_role": "OWNER", "_id": "user-1", "account_id": "ACC_other"}
            self.app.dependency_overrides[get_current_user] = lambda: owner
            self.assertEqual(self.client.patch(url).json(), {"status": "REVOKED"})
            service.assert_awaited_once_with(platform_admin_routes.db, "ACC_1", actor=owner, revoke=True)

    async def test_access_change_guards_and_restore(self):
        accounts = Mock(update_one=AsyncMock(), find_one=AsyncMock())
        database = {"customer_accounts": accounts}
        actor = {"_id": "user-1", "account_id": "ACC_self"}
        with self.assertRaises(HTTPException) as own:
            await set_customer_access(database, "ACC_self", actor=actor, revoke=True)
        self.assertEqual(own.exception.status_code, 409)
        accounts.update_one.assert_not_awaited()

        accounts.update_one.return_value.matched_count = 0
        accounts.find_one.return_value = {"status": "ACTIVE"}
        with self.assertRaises(HTTPException) as billed:
            await set_customer_access(database, "ACC_paid", actor=actor, revoke=True)
        self.assertEqual(billed.exception.status_code, 409)
        query, update = accounts.update_one.call_args.args
        self.assertEqual(query["subscription.plan"], "free")
        self.assertEqual(query["billing_version"], 1)
        self.assertIsNone(query["billing.checkout_operation"])
        self.assertEqual(update["$set"]["access_revoked_by"], "user-1")

        accounts.update_one.return_value.matched_count = 1
        self.assertEqual(await set_customer_access(database, "ACC_other", actor=actor, revoke=True), {"status": "REVOKED"})
        self.assertEqual(await set_customer_access(database, "ACC_other", actor=actor, revoke=False), {"status": "ACTIVE"})
        self.assertEqual(accounts.update_one.call_args.args[0], {"_id": "ACC_other", "status": "REVOKED"})

    async def test_snapshot_projects_usage_and_only_returns_the_account_owner_contact(self):
        owner_id = ObjectId()
        account = {
            "_id": "ACC_1", "name": "Customer One", "status": "ACTIVE", "setup_status": "COMPLETE",
            "owner_user_id": str(owner_id), "billing_version": 1,
            "created_at": datetime(2026, 11, 30),
            "subscription": {"plan": "team", "status": "active", "ai_allowance_version": 1,
                             "ai_usage_period_start": "2000-01-01T00:00:00Z", "payment_id": "private",
                             "usage": {"projects_used": 2, "managed_ai_credits_used": 20, "byok_ai_requests_used": 5},
                             "limits": {"projects_limit": 5, "managed_ai_credits_limit": 500, "byok_ai_requests_limit": 500}},
            "billing": {"status": "active", "started_at": 1796074835, "paid_until": 1798666835, "cancel_at_period_end": True,
                        "customer_id": "private-stripe-id"},
        }
        accounts, users = Mock(), Mock()
        db = {"customer_accounts": accounts, "users": users}
        first_page = accounts.find.return_value.sort.return_value.limit.return_value
        first_page.to_list = AsyncMock(return_value=[account, {"_id": "ACC_2"}])
        users.find.return_value.to_list = AsyncMock(return_value=[
            {"_id": owner_id, "account_id": "ACC_1", "name": "Account Owner", "email": "owner@example.com",
             "password": "private", "onboarding": {"onboarding_status": "in_progress", "context": "private"}},
            {"_id": str(owner_id), "account_id": "ACC_other", "email": "foreign@example.com"},
        ])
        users.aggregate.return_value.to_list = AsyncMock(return_value=[{"_id": "ACC_1", "count": 2}])
        snapshot = deepcopy(account)
        page = await list_customers(db, after=None, limit=1)
        self.assertEqual(page["next_cursor"], "ACC_1")
        self.assertEqual(len(page["items"]), 1)
        item = page["items"][0]
        self.assertEqual(item["owner"], {"name": "Account Owner", "email": "owner@example.com"})
        self.assertEqual(item["active_users"], 2)
        self.assertEqual(item["created_at"], datetime(2026, 11, 30, tzinfo=timezone.utc))
        self.assertEqual(item["onboarding_status"], "in_progress")
        self.assertEqual(item["subscription"]["ai_usage"]["managed_ai_credits"]["used"], 0)
        self.assertTrue(item["subscription"]["ai_period"]["projected"])
        self.assertEqual(item["subscription"]["cancel_at"], 1798666835)
        self.assertEqual(item["subscription"]["started_at"], 1796074835)
        self.assertIsNone(item["subscription"]["renews_at"])
        self.assertEqual(item["subscription"]["workspace_usage"]["projects"], {"used": 2, "limit": 5, "unlimited": False})
        self.assertNotIn("private", repr(page))
        self.assertEqual(account, snapshot)
        self.assertEqual(users.aggregate.call_args.args[0][0], {"$match": {"account_id": {"$in": ["ACC_1"]}, "account_state": "ACTIVE"}})

        first_page.to_list.return_value = [{"_id": "ACC_2", "subscription": account["subscription"]}]
        users.aggregate.return_value.to_list.return_value = []
        page = await list_customers(db, after="ACC_1", limit=1)
        self.assertEqual(accounts.find.call_args.args[0], {"_id": {"$gt": "ACC_1"}})
        self.assertIsNone(page["items"][0]["subscription"])
        self.assertIsNone(page["items"][0]["owner"])
        self.assertIsNone(page["next_cursor"])

        account["billing"]["cancel_at_period_end"] = False
        first_page.to_list.return_value = [account]
        with patch("app.services.platform_customers.timestamp", return_value=1796074835):
            page = await list_customers(db, after="ACC_0", limit=1, plan="paid")
        self.assertEqual(accounts.find.call_args.args[0], {"_id": {"$gt": "ACC_0"}, "billing_version": 1,
                                                          "subscription.plan": {"$in": ("team", "business", "enterprise")}})
        self.assertEqual(page["items"][0]["subscription"]["renews_at"], 1798666835)

        del account["billing"]["started_at"]
        account["billing"]["subscription_id"] = "binding-current"
        receipts = db["billing_payment_receipts"] = Mock()
        receipts.aggregate.return_value.to_list = AsyncMock(return_value=[{"_id": "ACC_1", "at": datetime(2026, 12, 1)}])
        page = await list_customers(db, after=None, limit=1)
        match = receipts.aggregate.call_args.args[0][0]["$match"]
        self.assertEqual(match["$or"], [{"account_id": "ACC_1", "binding_id": "binding-current"}])
        self.assertEqual(match["invoice.reason"], "subscription_create")
        self.assertEqual(page["items"][0]["subscription"]["activation_recorded_at"], datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertIsNone(page["items"][0]["subscription"]["started_at"])
