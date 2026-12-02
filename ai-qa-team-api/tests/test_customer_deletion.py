import asyncio
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from motor.motor_asyncio import AsyncIOMotorClient
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse

with patch.dict(os.environ, {
    "MONGO_URI": "mongodb://127.0.0.1:27017", "MONGO_DB": "deletion_route_fixtures",
    "REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379", "REDIS_USERNAME": "unused", "REDIS_PASSWORD": "unused",
    "SESSION_SECRET_KEY": "fixture-only", "JWT_SECRET_KEY": "fixture-only",
}):
    from app.routes import platform_admin_routes
    from app.services import customer_deletion as deletion
    from app.services.customer_deletion_fence import CustomerDeletionFence, FENCE_ID, fence_collection, maintenance_status, writer
    from app.utils.auth_dependency import get_current_user


class DeletionRouteTests(unittest.TestCase):
    def test_routes_are_default_off_and_owner_only(self):
        app = FastAPI()
        app.include_router(platform_admin_routes.router)
        client = TestClient(app)
        url = "/platform-admin/customers/ACC_fixture/deletion"
        actor = {"_id": "operator", "account_id": "ACC_operator", "platform_role": "OWNER"}
        app.dependency_overrides[get_current_user] = lambda: actor
        review = AsyncMock(return_value={"digest": "a" * 64, "counts": {"projects": 1}})
        erase = AsyncMock(return_value={"deleted": True})
        flags = platform_admin_routes.settings.features
        with patch.object(flags, "platform_customer_deletion", False):
            self.assertEqual(client.get(url).status_code, 404)
        with (patch.object(flags, "platform_customer_deletion", True),
              patch.object(platform_admin_routes, "review_customer_deletion", review),
              patch.object(platform_admin_routes, "erase_customer", erase)):
            actor["platform_role"] = "ADMIN"
            self.assertEqual(client.get(url).status_code, 403)
            self.assertEqual(client.request("DELETE", url, json={"digest": "a" * 64}).status_code, 403)
            erase.assert_not_awaited()
            actor["platform_role"] = "OWNER"
            self.assertEqual(client.get(url).headers["Cache-Control"], "private, no-store")
            self.assertEqual(client.request("DELETE", url, json={"digest": "wrong"}).status_code, 422)
            self.assertEqual(client.request("DELETE", url, json={"digest": "a" * 64}).json(), {"deleted": True})
            erase.assert_awaited_once_with(platform_admin_routes.db, "ACC_fixture", actor, "a" * 64)


MONGO_URI = os.getenv("CUSTOMER_DELETION_TEST_MONGO_URI")


@unittest.skipUnless(MONGO_URI, "Requires a disposable local Mongo replica set")
class CustomerDeletionMongoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = urlsplit(MONGO_URI)
        self.assertEqual(url.scheme, "mongodb")
        self.assertIn(url.hostname, ("127.0.0.1", "localhost"))
        self.client = AsyncIOMotorClient(MONGO_URI, serverSelectionTimeoutMS=3000)
        self.database = self.client["customer_deletion_fixture_" + uuid4().hex]
        self.actor = {"_id": "operator", "account_id": "ACC_operator"}
        self.fence = fence_collection(self.database)
        await self.fence.insert_one({"_id": FENCE_ID, "mode": "paused", "window": "fixture-window", "admitted": []})

    async def asyncTearDown(self):
        if hasattr(self, "database") and self.database.name.startswith("customer_deletion_fixture_"):
            await self.client.drop_database(self.database.name)
            self.client.close()

    async def _seed(self):
        await self.database["customer_accounts"].insert_one({"_id": "ACC_fixture", "status": "REVOKED", "billing_version": 1,
            "subscription": {"plan": "free"}, "billing": {"status": "ended"}})
        await self.database["users"].insert_one({"_id": "member", "email": "member@example.test", "account_id": "ACC_fixture"})
        await self.database["projects"].insert_many([{"project_id": "PRJ_current", "account_id": "ACC_fixture"},
                                                       {"project_id": "PRJ_foreign", "account_id": "ACC_foreign"}])
        await self.database["stories"].insert_many([{"_id": "historical", "project_id": "PRJ_old"},
                                                      {"_id": "current", "project_id": "PRJ_current"},
                                                      {"_id": "foreign", "project_id": "PRJ_foreign", "created_by": "member@example.test"}])
        await self.database["billing_payment_receipts"].insert_one({"_id": "paid", "account_id": "ACC_fixture"})

    async def test_review_maps_legacy_and_deletes_only_reviewed_ownership(self):
        await self._seed()
        with self.assertRaisesRegex(HTTPException, "missing a verified account mapping"):
            await deletion.review_customer_deletion(self.database, "ACC_fixture", self.actor)
        await deletion.remember_project_owner(self.database, "PRJ_old", "ACC_fixture", source="fixture")
        with self.assertRaisesRegex(HTTPException, "conflicts"):
            await deletion.remember_project_owner(self.database, "PRJ_old", "ACC_foreign", source="fixture")
        review = await deletion.review_customer_deletion(self.database, "ACC_fixture", self.actor)
        self.assertEqual(review["counts"]["stories"], 2)
        self.assertNotIn("billing_payment_receipts", review["counts"])
        await self.database["stories"].insert_one({"_id": "changed", "project_id": "PRJ_current"})
        with self.assertRaisesRegex(HTTPException, "inventory changed"):
            await deletion.erase_customer(self.database, "ACC_fixture", self.actor, review["digest"])
        review = await deletion.review_customer_deletion(self.database, "ACC_fixture", self.actor)
        cache = Mock()
        with patch.object(deletion.session_cache, "redis_client", cache):
            result = await deletion.erase_customer(self.database, "ACC_fixture", self.actor, review["digest"])
        self.assertTrue(result["deleted"])
        cache.delete.assert_called_once_with("refresh:member@example.test")
        self.assertEqual(await self.database["stories"].distinct("_id"), ["foreign"])
        self.assertIsNone(await self.database["users"].find_one({"_id": "member"}))
        self.assertIsNone(await self.database["customer_accounts"].find_one({"_id": "ACC_fixture"}))
        self.assertIsNotNone(await self.database["billing_payment_receipts"].find_one({"_id": "paid"}))
        self.assertIsNotNone(await self.database[deletion.RECEIPTS].find_one({"_id": "ACC_fixture"}))

    async def test_fence_drains_requests_through_asgi_background_completion(self):
        await self.fence.update_one({"_id": FENCE_ID}, {"$set": {"mode": "open"}})
        entered, complete = asyncio.Event(), asyncio.Event()
        app = FastAPI()
        app.add_middleware(CustomerDeletionFence, database=self.database)

        async def writing():
            entered.set()
            await complete.wait()

        @app.post("/work")
        async def work():
            return JSONResponse({"ok": True}, background=BackgroundTask(writing))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            request = asyncio.create_task(client.post("/work"))
            try:
                await asyncio.wait_for(entered.wait(), timeout=4)
                await self.fence.update_one({"_id": FENCE_ID}, {"$set": {"mode": "draining"}})
                self.assertEqual((await client.post("/work")).status_code, 503)
                self.assertEqual((await maintenance_status(self.database))["in_flight"], 1)
                self.assertEqual((await self.fence.update_one({"_id": FENCE_ID, "admitted": []}, {"$set": {"mode": "paused"}})).matched_count, 0)
            finally:
                complete.set()
                await request
        self.assertEqual((await maintenance_status(self.database))["in_flight"], 0)
        self.assertEqual((await self.fence.update_one({"_id": FENCE_ID, "admitted": []}, {"$set": {"mode": "paused"}})).matched_count, 1)

    async def test_review_blocks_foreign_scope_and_external_artifacts(self):
        await self._seed()
        await deletion.remember_project_owner(self.database, "PRJ_old", "ACC_fixture", source="fixture")
        await self.database["stories"].update_one({"_id": "current"}, {"$set": {"account_id": "ACC_foreign"}})
        with self.assertRaisesRegex(HTTPException, "different account"):
            await deletion.review_customer_deletion(self.database, "ACC_fixture", self.actor)
        await self.database["stories"].update_one({"_id": "current"}, {"$unset": {"account_id": ""}})
        await self.database["executions"].insert_one({"project_id": "PRJ_current"})
        with self.assertRaisesRegex(HTTPException, "storage cleanup"):
            await deletion.review_customer_deletion(self.database, "ACC_fixture", self.actor)

    async def test_interrupted_writer_keeps_its_admission(self):
        await self.fence.update_one({"_id": FENCE_ID}, {"$set": {"mode": "open"}})
        entered = asyncio.Event()

        async def request():
            async with writer(self.database):
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(request())
        await asyncio.wait_for(entered.wait(), timeout=4)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual((await maintenance_status(self.database))["in_flight"], 1)

    async def test_failed_receipt_write_rolls_back_customer_deletion(self):
        await self._seed()
        await deletion.remember_project_owner(self.database, "PRJ_old", "ACC_fixture", source="fixture")
        await self.database[deletion.RECEIPTS].insert_one({"_id": "ACC_fixture"})
        review = await deletion.review_customer_deletion(self.database, "ACC_fixture", self.actor)
        with (patch.object(deletion.session_cache, "redis_client", Mock()), self.assertRaises(HTTPException)):
            await deletion.erase_customer(self.database, "ACC_fixture", self.actor, review["digest"])
        self.assertIsNotNone(await self.database["customer_accounts"].find_one({"_id": "ACC_fixture"}))
        self.assertIsNotNone(await self.database["stories"].find_one({"_id": "historical"}))
        self.assertIsNotNone(await self.database["users"].find_one({"_id": "member"}))
