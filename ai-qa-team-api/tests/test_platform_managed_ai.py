import os
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

with patch.dict(os.environ, {
    "MONGO_URI": "mongodb://127.0.0.1:27017", "MONGO_DB": "managed_ai_route_fixtures",
    "REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379", "REDIS_USERNAME": "unused", "REDIS_PASSWORD": "unused",
    "SESSION_SECRET_KEY": "fixture-only", "JWT_SECRET_KEY": "fixture-only",
}):
    from app.routes import platform_admin_routes
    from app.services.platform_managed_ai import recent_managed_ai_runs
    from app.utils.auth_dependency import get_current_user


ACCOUNT = "ACC_" + "a" * 32


class ManagedAIRouteTests(unittest.TestCase):
    def test_account_activity_is_owner_only_and_private(self):
        app = FastAPI()
        app.include_router(platform_admin_routes.router)
        client = TestClient(app)
        path = f"/platform-admin/customers/{ACCOUNT}/managed-ai"
        with patch.object(platform_admin_routes, "recent_managed_ai_runs", new=AsyncMock(return_value={"items": []})) as recent:
            self.assertEqual(client.get(path).status_code, 401)
            app.dependency_overrides[get_current_user] = lambda: {"platform_role": "ADMIN"}
            self.assertEqual(client.get(path).status_code, 403)
            recent.assert_not_awaited()
            app.dependency_overrides[get_current_user] = lambda: {"platform_role": "OWNER"}
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "private, no-store")
            recent.assert_awaited_once_with(platform_admin_routes.db, ACCOUNT)


class ManagedAIActivityTests(unittest.IsolatedAsyncioTestCase):
    async def test_filters_to_managed_account_and_matches_reservations_by_usage_id(self):
        usage = MagicMock()
        reservations = MagicMock()
        cursor = usage.find.return_value
        cursor.sort.return_value.limit.return_value.to_list = AsyncMock(return_value=[
            {"usage_id": "AIU-1", "operation_type": "TEST_DESIGN", "story_id": "S001",
             "scenario_id": "SC001", "total_tokens": 1315, "started_at": datetime(2026, 12, 3)},
            {"usage_id": "AIU-2", "operation_type": "STORY_ANALYSIS"},
        ])
        reservations.find.return_value.to_list = AsyncMock(return_value=[
            {"_id": "AIU-1", "state": "SETTLED", "reserved_micro_usd": 214500, "actual_micro_usd": 305},
        ])
        result = await recent_managed_ai_runs({"ai_usage_records": usage, "ai_spend_reservations": reservations}, ACCOUNT)
        self.assertEqual(usage.find.call_args.args[0], {"billing_owner": ACCOUNT, "ai_mode": "MANAGED"})
        self.assertNotIn("user_email", usage.find.call_args.args[1])
        self.assertEqual(reservations.find.call_args.args[0], {"_id": {"$in": ["AIU-1", "AIU-2"]}, "owner": ACCOUNT})
        first, legacy = result["items"]
        self.assertEqual(first["started_at"].tzinfo, timezone.utc)
        self.assertEqual(first["scenario_id"], "SC001")
        self.assertEqual(first["reservation"], {"state": "SETTLED", "reserved_micro_usd": 214500, "actual_micro_usd": 305})
        self.assertIsNone(legacy["reservation"])
