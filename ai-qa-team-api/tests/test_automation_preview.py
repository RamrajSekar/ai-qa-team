from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app.services.automation_preview import LOGIN_URL, orangehrm_preview
from app.services.orangehrm_automation import compile_pilot


class AutomationPreviewTests(IsolatedAsyncioTestCase):
    async def test_preview_uses_approved_steps_and_project_environment_without_credentials(self):
        approval = {"version_id": "approved-version", "case": {"title": "Sign in to OrangeHRM",
            "procedure": [
                {"instruction": "Open the OrangeHRM login page.", "expected": "The login form is visible."},
                {"instruction": "Sign in with the selected environment role.", "expected": "The OrangeHRM dashboard loads."},
                {"instruction": "Check the user's profile.", "expected": "The employee ID is correct."},
            ], "assertions": ["The navigation menu is visible."]}}
        environments = AsyncMock()
        environments.find_one.return_value = {"base_url": LOGIN_URL, "revision": 3}
        with patch("app.services.automation_preview.TestResults.eligible", return_value=(approval, None)) as eligible:
            result = await orangehrm_preview({"environments": environments}, "project", "case", "environment")

        eligible.assert_awaited_once_with("project", "case")
        environments.find_one.assert_awaited_once_with(
            {"project_id": "project", "env_id": "environment"}, {"_id": 0, "base_url": 1, "revision": 1},
        )
        self.assertFalse(result["execution_ready"])
        self.assertEqual(result["version_id"], "approved-version")
        self.assertEqual(result["target_url"], LOGIN_URL)
        self.assertEqual(result["steps"][1]["proposed_actions"][-1], "Click Login")
        self.assertEqual(result["steps"][1]["proposed_check"], "Dashboard heading is visible")
        self.assertFalse(result["steps"][2]["proposed_actions"])
        self.assertIsNone(result["steps"][2]["proposed_check"])
        self.assertIsNone(result["additional_expectations"][0]["proposed_check"])
        self.assertFalse(compile_pilot(result))
        result["steps"].pop()
        result["additional_expectations"] = []
        self.assertTrue(compile_pilot(result))
        result["steps"].reverse()
        self.assertFalse(compile_pilot(result))

    async def test_requires_current_approval_and_exact_saved_pilot_url(self):
        environments = AsyncMock()
        db = {"environments": environments}
        with patch("app.services.automation_preview.TestResults.eligible", return_value=(None, None)):
            with self.assertRaises(HTTPException) as error:
                await orangehrm_preview(db, "project", "case", "environment")
        self.assertEqual(error.exception.status_code, 409)
        environments.find_one.assert_not_awaited()

        with patch("app.services.automation_preview.TestResults.eligible", return_value=({"version_id": "approved"}, None)):
            for environment, status in ((None, 404), ({"base_url": LOGIN_URL + "?other=1"}, 422)):
                with self.subTest(status=status):
                    environments.find_one.return_value = environment
                    with self.assertRaises(HTTPException) as error:
                        await orangehrm_preview(db, "project", "case", "environment")
                    self.assertEqual(error.exception.status_code, status)
