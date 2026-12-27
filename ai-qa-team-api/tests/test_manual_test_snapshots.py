import unittest
from base64 import b64encode
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from PIL import Image, PngImagePlugin

from app.routes import test_result_routes as routes
from app.services.manual_test_snapshots import COLLECTION, MAX_BYTES, ManualTestSnapshots, automatic_snapshot, sanitize_snapshot

EXECUTION = "e" * 32
RUN = "a" * 32


def screenshot():
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Comment", "embedded source metadata")
    output = BytesIO()
    Image.new("RGB", (3, 4), "purple").save(output, "PNG", pnginfo=metadata)
    return output.getvalue()


class ManualSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.images = AsyncMock()
        self.db = {
            COLLECTION: self.images,
            "manual_test_executions": AsyncMock(),
            "test_results": AsyncMock(),
        }
        self.db["manual_test_executions"].find_one.return_value = {"_id": EXECUTION}
        self.db["test_results"].find_one.return_value = {"_id": RUN}
        self.images.update_one.return_value = SimpleNamespace(modified_count=1)
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[routes.get_current_user] = lambda: {"id": "member"}
        for dependency in routes.router.dependencies:
            app.dependency_overrides[dependency.dependency] = lambda: None
        self.client = await self.enterAsyncContext(AsyncClient(transport=ASGITransport(app=app), base_url="http://test"))
        self.enterContext(patch.object(routes, "db", self.db))
        self.member = self.enterContext(patch.object(routes, "require_project_member", new_callable=AsyncMock))
        self.path = f"/projects/P1/test-results/executions/{EXECUTION}/snapshots"

    async def test_result_upload_matches_parent_and_writes_only_snapshot_collection(self):
        request = await self.client.post(
            self.path, params={"run_id": RUN}, headers={"Content-Type": "image/png"}, content=screenshot(),
        )
        self.assertEqual(request.status_code, 201, request.text)
        self.assertEqual(request.headers["cache-control"], "private, no-store")
        self.assertNotIn("data", request.json())
        self.member.assert_awaited_once_with("P1", {"id": "member"})
        result_filter = self.db["test_results"].find_one.call_args.args[0]
        self.assertEqual(
            (result_filter["project_id"], result_filter["execution_id"], result_filter["run_id"]),
            ("P1", EXECUTION, RUN),
        )
        self.assertEqual(result_filter["lifecycle"]["$in"], ["completed", "cancelled"])
        criteria, write = self.images.update_one.call_args.args
        self.assertEqual(criteria["items.2"], {"$exists": False})
        self.assertEqual(criteria["items.snapshot_id"]["$ne"], request.json()["snapshot_id"])
        self.assertEqual(write["$push"]["items"]["snapshot_id"], request.json()["snapshot_id"])
        self.db["test_results"].update_one.assert_not_awaited()

    async def test_missing_or_unauthorized_parent_never_reads_evidence(self):
        self.db["test_results"].find_one.return_value = None
        self.assertEqual((await self.client.get(self.path, params={"run_id": RUN})).status_code, 404)
        self.member.side_effect = HTTPException(403, "Project access denied")
        self.assertEqual((await self.client.get(self.path + "/" + "b" * 64)).status_code, 403)
        self.images.find_one.assert_not_awaited()

    async def test_snapshot_is_scoped_to_a_completed_automated_case_that_needs_attention(self):
        executions = self.db["manual_test_executions"]
        executions.find_one.return_value = {
            "manifest": {"mode": "automated", "cases": [{"testcase_id": "TC1"}, {"testcase_id": "TC2"}]},
            "case_runs": [{"verdict": "needs_review"}, {"verdict": "passed"}],
            "dispatch_requested_by": "member",
        }
        with patch.object(routes, "project_automation_available", return_value=True):
            result = await self.client.post(
                self.path, params={"case_id": "TC1"}, headers={"Content-Type": "image/png"}, content=screenshot(),
            )
            self.assertEqual(result.status_code, 201, result.text)
            self.assertEqual(self.images.update_one.call_args.args[0]["case_id"], "TC1")
            parent_filter = executions.find_one.call_args.args[0]
            self.assertEqual(parent_filter, {"project_id": "P1", "execution_id": EXECUTION,
                                             "manifest.mode": "automated", "lifecycle": "completed"})
            self.assertEqual((await self.client.get(self.path, params={"case_id": "TC2"})).status_code, 404)
            self.assertEqual((await self.client.get(self.path, params={"case_id": "TC1", "run_id": RUN})).status_code, 422)
        executions.find_one_and_update.assert_not_awaited()

    async def test_automatic_snapshot_metadata_and_bytes_use_authorized_case_routes(self):
        item = {"step": "step:1", "png": b64encode(screenshot()).decode()}
        self.assertIsNone(automatic_snapshot(item, {"step:1": "needs_review"}))
        self.assertIsNone(automatic_snapshot({**item, "png": "invalid"}, {"step:1": "failed"}))
        snapshot = automatic_snapshot(item, {"step:1": "failed"})
        self.assertNotIn(b"embedded source metadata", snapshot["data"])
        self.db["manual_test_executions"].find_one.return_value = {
            "manifest": {"cases": [{"testcase_id": "TC1"}]},
            "case_runs": [{"verdict": "failed", "automatic_snapshot": snapshot}],
            "dispatch_requested_by": "member",
        }
        self.images.find_one.return_value = None
        with patch.object(routes, "project_automation_available", return_value=True):
            listed = await self.client.get(self.path, params={"case_id": "TC1"})
            self.assertEqual(listed.status_code, 200)
            self.assertNotIn("data", listed.json()["snapshots"][0])
            self.assertEqual(listed.json()["snapshots"][0]["source"], "automatic")
            image = await self.client.get(f'{self.path}/{snapshot["snapshot_id"]}', params={"case_id": "TC1"})
            self.assertEqual(image.json()["base64"], b64encode(snapshot["data"]).decode())
            self.assertEqual((await self.client.get(self.path, params={"case_id": "TC2"})).status_code, 404)

    async def test_rejects_invalid_and_oversized_uploads(self):
        for media_type, data, status in (
            ("image/svg+xml", b"<svg/>", 415),
            ("image/png", b"not an image", 422),
            ("image/png", b"x" * (MAX_BYTES + 1), 413),
        ):
            result = await self.client.post(self.path, headers={"Content-Type": media_type}, content=data)
            self.assertEqual(result.status_code, status)
        self.images.update_one.assert_not_awaited()

    async def test_repeated_upload_at_limit_returns_existing_metadata(self):
        service = ManualTestSnapshots(self.db, "P1", EXECUTION, None)
        original = await service.add(screenshot(), "image/png")
        self.images.update_one.return_value.modified_count = 0
        self.images.find_one.return_value = {"items": [original]}
        self.assertEqual(await service.add(screenshot(), "image/png"), original)
        self.images.find_one.return_value = {"items": []}
        with self.assertRaises(HTTPException) as error:
            await service.add(screenshot(), "image/png")
        self.assertEqual(error.exception.status_code, 409)

    def test_image_metadata_is_stripped(self):
        source = screenshot()
        self.assertIn(b"embedded source metadata", source)
        sanitized, width, height = sanitize_snapshot(source, "image/png")
        self.assertNotIn(b"embedded source metadata", sanitized)
        self.assertEqual((width, height), (3, 4))
