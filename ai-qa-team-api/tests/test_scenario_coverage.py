import json
import unittest
from copy import deepcopy
from types import SimpleNamespace

from fastapi import HTTPException

import test_requirement_contexts as fixtures
from app.models.product_knowledge import ReviewStoryAnalysis
from app.services.approved_story_context import ApprovedStoryContext
from app.services.knowledge_test_design import KnowledgeTestDesign
from app.services.scenario_coverage import ScenarioCoverage


class ScenarioCoverageTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.RequirementTests.asyncSetUp
    approved = fixtures.RequirementTests.approved

    async def destination(self, criteria):
        await self.db["stories"].insert_one({
            "_id": "destination", "project_id": "P1", "story_id": "ST2", "title": "Edit draft",
            "description": "Review the draft workflow.", "acceptance_criteria": criteria,
        })
        self.usage.execute.return_value = SimpleNamespace(text=json.dumps({"summary": "Review", "findings": []}))
        analysis = await self.service.analyze("P1", self.user, "ST2", analysis_mode="story_only")
        await self.service.review_analysis("P1", "reviewer", "ST2", analysis["analysis_id"], ReviewStoryAnalysis(resolutions=[]))
        self.usage.execute.reset_mock()

    async def source(self):
        context = await ApprovedStoryContext(self.db).prepare("P1", "ST1")
        scenario = {
            "_id": "source", "scenario_id": "SC1", "project_id": "P1", "story_id": "ST1",
            "approved": True, "approved_by": "first-reviewer", "status": "pending", "spec_kind": "coverage-intent-v1",
            "title": "Save draft", "description": "Draft workflow", "purpose": "Confirm save behavior",
            "role": "Editor", "preconditions": ["A draft exists"], "coverage_type": "happy_path",
            "expected_outcome": "Show Draft saved.", "acceptance_criteria_refs": ["Show Draft saved."],
            "rule_references": [], "knowledge_version_id": context["knowledge"]["version_id"],
            "story_analysis_id": context["analysis"]["analysis_id"],
            **{key: context[key] for key in ("requirements_context_id", "requirements_context_digest", "target_release")},
        }
        await self.db["scenarios"].insert_one(scenario)
        return scenario

    @staticmethod
    def selection(preview):
        match = preview["criteria"][0]["matches"][0]
        return SimpleNamespace(revision=preview["revision"], criterion="Show Draft saved.",
                               scenario_id=match["scenario_id"], approval_digest=match["approval_digest"])

    async def test_only_current_approved_same_project_matches_and_link_preserves_history(self):
        await self.destination("Show Draft saved.")
        source = await self.source()
        scenarios = self.db["scenarios"]
        await scenarios.insert_one({**source, "_id": "foreign", "scenario_id": "SC2", "project_id": "P2"})
        await scenarios.insert_one({**source, "_id": "draft", "scenario_id": "SC3", "approved": False})
        await scenarios.insert_one({**source, "_id": "release", "scenario_id": "SC4", "target_release": "Later"})
        await scenarios.insert_one({**source, "_id": "stale", "scenario_id": "SC5", "story_analysis_id": "old"})
        coverage = ScenarioCoverage(self.db)
        preview = await coverage.preview("P1", "ST2")
        self.assertEqual([row["scenario_id"] for row in preview["criteria"][0]["matches"]], ["SC1"])
        self.assertFalse(preview["criteria"][0]["covered"])
        self.assertTrue((await coverage.preview("P1", "ST1"))["criteria"][0]["covered"])
        before = deepcopy(scenarios.docs)
        selection = self.selection(preview)
        for _ in range(2):
            linked = await coverage.link("P1", "ST2", self.user, selection)
            self.assertTrue(linked["criteria"][0]["covered"])
        self.assertEqual(before, scenarios.docs)
        self.assertEqual(len(self.db["scenario_coverage_links"].docs), 1)

        items, _ = await KnowledgeTestDesign(self.db, self.usage).scenarios(
            "P1", self.user, {"story_id": "ST2"}, 3, "basic", approved_story=True,
        )
        self.assertEqual(items, [])
        self.usage.execute.assert_not_called()

        scenarios.docs[0]["approved"] = False
        self.assertFalse((await coverage.preview("P1", "ST2"))["criteria"][0]["covered"])
        with self.assertRaises(HTTPException) as stale:
            await coverage.link("P1", "ST2", self.user, selection)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(len(self.db["scenario_coverage_links"].docs), 1)

    async def test_generation_only_uses_remaining_criteria_and_rejects_covered_quote(self):
        remaining = "Show a warning for drafts without a title."
        await self.destination(f"Show Draft saved.\n{remaining}")
        source = await self.source()
        coverage = ScenarioCoverage(self.db)
        await coverage.link("P1", "ST2", self.user, self.selection(await coverage.preview("P1", "ST2")))
        design = KnowledgeTestDesign(self.db, self.usage)
        model_result = {
            **{key: source[key] for key in ("description", "purpose", "role", "preconditions", "coverage_type", "rule_references")},
            "title": "Warn when a title is absent", "expected_outcome": remaining,
        }
        for references in (["criterion:2"], ["Show Draft saved."]):
            self.usage.execute.return_value = SimpleNamespace(text=json.dumps({
                "scenarios": [{**model_result, "acceptance_criteria_refs": references}],
            }))
            if references == ["criterion:2"]:
                items, _ = await design.scenarios("P1", self.user, {"story_id": "ST2"}, 1, "basic", approved_story=True)
                self.assertEqual(items[0]["acceptance_criteria_refs"], [remaining])
                request = self.usage.execute.call_args.args[3]
                prompt = json.loads(request.prompt)
                self.assertEqual(prompt["acceptance_criteria_options"], {"criterion:2": remaining})
                self.assertEqual(prompt["story"]["acceptance_criteria"], remaining)
            else:
                with self.assertRaisesRegex(HTTPException, "outside the uncovered scope"):
                    await design.scenarios("P1", self.user, {"story_id": "ST2"}, 1, "basic", approved_story=True)
