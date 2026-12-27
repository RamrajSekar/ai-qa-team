from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException

from app.config import FeatureFlags, settings
from app.routes import test_design_routes as routes
from app.services.automation_preview import LOGIN_URL
from app.services.orangehrm_automation import RUNS
from app.workers.orangehrm_automation_worker import sign_in_messages
from test_visual_specifications import Collection


class EnvironmentCollection(Collection):
    async def find_one(self, query, projection=None):
        return await super().find_one(query)


class SignInDiagnosticsTests(TestCase):
    def test_only_approved_reason_codes_for_sign_in_steps_are_publishable(self):
        checks = {"step:0": "passed", "step:1": "needs_review"}
        steps = {"step:1"}
        message = sign_in_messages({"step:1": "dashboard_timeout"}, checks, steps)
        self.assertIn("15-second", message["step:1"])
        for reasons in ({"step:0": "dashboard_timeout"}, {"step:1": "sign_in_rejected"},
                        {"step:1": "arbitrary provider text"}):
            with self.subTest(reasons=reasons), self.assertRaises(RuntimeError):
                sign_in_messages(reasons, checks, steps)


class OrangeHRMRunTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = {RUNS: Collection(), "environments": EnvironmentCollection({
            "project_id": "P1", "env_id": "ENV1", "base_url": LOGIN_URL, "revision": 2,
            "credentials": [{"role": "QA", "credential_id": "id", "password_configured": True,
                             "username": "fixture-user"}], "secret_payload": {"ciphertext": "fixture-envelope"},
        })}
        self.user = {"_id": "reviewer", "role": "ADMIN"}
        approval = {"version_id": "a" * 32, "case": {"title": "Sign in", "procedure": [
            {"instruction": "Sign in with the selected environment role", "expected": "The dashboard loads"},
        ]}}

        async def member(project, user):
            if project != "P1":
                raise HTTPException(404)

        async def admin(project, user):
            await member(project, user)
            if user["role"] != "ADMIN":
                raise HTTPException(403)

        for target, name, value in (
            (routes, "db", self.db), (routes, "require_project_member", member), (routes, "require_project_admin", admin),
            (settings, "features", FeatureFlags(test_generation=True, automation_preview=True, orangehrm_automation=True)),
            (settings, "app_env", "test"), (settings, "visual_runner_python", "python"),
            (settings, "visual_runner_chrome", "chrome"), (settings, "visual_runner_driver", "chromedriver"),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        eligibility = patch("app.services.automation_preview.TestResults.eligible", return_value=(approval, None))
        eligibility.start()
        self.addCleanup(eligibility.stop)
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[routes.get_current_user] = lambda: self.user
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        self.path = "/projects/P1/test-design/cases/TC1/automation-runs"
        self.selection = {"browser": "local", "environment_id": "ENV1", "environment_revision": 2, "role": "QA",
                          "version_id": "a" * 32, "idempotency_key": "b" * 32}

    async def test_start_is_scoped_idempotent_and_keeps_credentials_out_of_storage_and_response(self):
        first = await self.client.post(self.path, json=self.selection)
        self.assertEqual(first.status_code, 202, first.text)
        self.assertEqual(first.json()["state"], "queued")
        second = await self.client.post(self.path, json=self.selection)
        self.assertEqual(second.json()["run_id"], first.json()["run_id"])
        self.assertEqual(len(self.db[RUNS].docs), 1)
        self.assertNotIn("fixture-user", repr(self.db[RUNS].docs))
        self.assertNotIn("fixture-envelope", repr(self.db[RUNS].docs))
        self.assertNotIn("manifest", first.json())
        self.assertEqual((await self.client.get(self.path)).json()["run_id"], first.json()["run_id"])
        self.assertEqual((await self.client.get(self.path.replace("/P1/", "/P2/"))).status_code, 404)
        cancel = await self.client.post("/projects/P1/test-design/automation-runs/" + first.json()["run_id"] + "/cancel")
        self.assertEqual(cancel.json()["state"], "cancelled")

    async def test_stale_preview_unqualified_hosted_browser_and_non_admin_cannot_start(self):
        stale = await self.client.post(self.path, json={**self.selection, "environment_revision": 1})
        self.assertEqual(stale.status_code, 409)
        with patch.object(settings, "orangehrm_browserstack_proxy", None):
            hosted = await self.client.post(self.path, json={**self.selection, "browser": "browserstack"})
        self.assertEqual(hosted.status_code, 409)
        self.user["role"] = "MEMBER"
        self.assertEqual((await self.client.post(self.path, json=self.selection)).status_code, 403)
        self.assertFalse(self.db[RUNS].docs)
