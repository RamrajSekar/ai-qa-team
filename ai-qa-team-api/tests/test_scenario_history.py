import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.models.scenario_model import ScenarioUpdate
from app.routes import scenario_routes as routes


class ScenarioHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.user = {"email": "reviewer@example.test"}
        self.scenario = {
            "scenario_id": "SC1", "project_id": "P1", "story_id": "ST1", "title": "Save a draft",
            "created_by": self.user["email"], "status": "pending", "approved": False,
        }
        self.collection = AsyncMock()

        async def update(scope, change):
            if "approved" in scope and self.scenario["approved"]:
                return SimpleNamespace(matched_count=0)
            self.scenario.update(change["$set"])
            return SimpleNamespace(matched_count=1)

        self.collection.find_one.return_value = self.scenario
        self.collection.update_one.side_effect = update
        self.enterContext(patch.object(routes, "db", {"scenarios": self.collection}))
        self.member = self.enterContext(patch.object(routes, "require_project_member", new_callable=AsyncMock))

    async def test_approval_captures_actor_and_retry_preserves_prior_attribution(self):
        result = await routes.approve_scenario("SC1", self.user)
        self.assertEqual(result.approved_by, self.user["email"])
        self.scenario["approved_by"] = "earlier@example.test"
        self.assertEqual((await routes.approve_scenario("SC1", self.user)).approved_by, "earlier@example.test")
        result = await routes.unapprove_scenario("SC1", self.user)
        self.assertIsNone(result.approved_by)
        self.assertIsNone(result.rejected_by)
        self.member.assert_awaited_with("P1", self.user)

    async def test_explicit_rejection_records_actor_and_edit_returns_to_review(self):
        result = await routes.update_scenario("SC1", ScenarioUpdate(status="rejected"), self.user)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.rejected_by, self.user["email"])
        self.assertFalse(result.approved)
        result = await routes.update_scenario("SC1", ScenarioUpdate(title="Revised draft"), self.user)
        self.assertEqual(result.status, "pending")
        self.assertIsNone(result.rejected_by)
