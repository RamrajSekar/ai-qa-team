"""Project-scoped reuse of existing approved scenario coverage."""
from datetime import datetime, timezone

from fastapi import HTTPException
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from app.models.test_design import ScenarioIntent
from app.services.approved_story_context import ApprovedStoryContext
from app.services.approved_visual_run import digest
from app.services.knowledge_test_design import KnowledgeTestDesign
from app.services.story_requirements import requirements_digest


APPROVAL_PINS = ("requirements_context_id", "requirements_context_digest")


class ScenarioCoverage:
    def __init__(self, database):
        self.db = database
        self.design = KnowledgeTestDesign(database)

    async def preview(self, project, story_id):
        _, _, context = await ApprovedStoryContext(self.db).capture(project, story_id)
        return await self.for_context(project, context["requirements_story"], context)

    async def for_context(self, project, story, context):
        project_scope = {"project_id": project}
        story_id = story["story_id"]
        release = context.get("target_release") or "Current"
        revision = digest({
            "requirements": requirements_digest(story),
            "release": release,
            "changes": context.get("approved_requirement_changes", []),
        })
        criteria = list(dict.fromkeys(self.design.criteria_options(story).values()))
        if not criteria:
            return {"revision": revision, "criteria": []}

        related = {criterion: [] for criterion in criteria}
        contexts = {}
        query = {**project_scope, "approved": True, "spec_kind": "coverage-intent-v1",
                 "acceptance_criteria_refs": {"$in": criteria}}
        for scenario in await self.db["scenarios"].find(query).to_list(None):
            if scenario.get("status") == "rejected" or (scenario.get("target_release") or "Current") != release:
                continue
            source = await self.current_source(project, scenario, contexts)
            if source is None:
                continue
            for criterion in source["acceptance_criteria_refs"]:
                if criterion in related:
                    related[criterion].append(source)

        links = self.db["scenario_coverage_links"].find({**project_scope, "story_id": story_id, "revision": revision})
        linked = {(row["criterion"], row["scenario_id"], row["approval_digest"]) for row in await links.to_list(None)}
        rows = []
        for criterion, matches in related.items():
            matches.sort(key=lambda row: row["scenario_id"])
            coverage = [{**match, "linked": (criterion, match["scenario_id"], match["approval_digest"]) in linked,
                         "same_story": match["story_id"] == story_id} for match in matches]
            rows.append({"criterion": criterion, "covered": any(row["linked"] or row["same_story"] for row in coverage),
                         "matches": coverage})
        return {"revision": revision, "criteria": rows}

    async def current_source(self, project, scenario, contexts):
        story_id = scenario.get("story_id")
        identity = scenario.get("requirements_context_id")
        key = (story_id, identity)
        if key not in contexts:
            try:
                context = await self.design.knowledge.generation_context(project, story_id, identity)
                story = context.get("requirements_story") or await self.design.knowledge.story(project, story_id)
                contexts[key] = (context, story)
            except HTTPException as exc:
                if exc.status_code not in (404, 409):
                    raise
                contexts[key] = None
        if contexts[key] is None:
            return None
        context, story = contexts[key]
        if (any(scenario.get(field) != context.get(field) for field in APPROVAL_PINS)
                or scenario.get("knowledge_version_id") != context["knowledge"]["version_id"]
                or scenario.get("story_analysis_id") != context["analysis"]["analysis_id"]):
            return None
        try:
            intent = ScenarioIntent(**{field: scenario.get(field) for field in ScenarioIntent.model_fields})
            self.design.references(intent, story, context["knowledge"])
        except (ValidationError, HTTPException):
            return None
        source = {"scenario_id": scenario["scenario_id"], "story_id": story_id, "title": intent.title,
                  "role": intent.role, "purpose": intent.purpose, "coverage_type": intent.coverage_type,
                  "preconditions": intent.preconditions, "expected_outcome": intent.expected_outcome,
                  "acceptance_criteria_refs": list(dict.fromkeys(intent.acceptance_criteria_refs))}
        source["approval_digest"] = digest({
            "intent": intent.model_dump(), "scenario_id": scenario["scenario_id"], "story_id": story_id,
            **{field: scenario.get(field) for field in (*APPROVAL_PINS, "knowledge_version_id", "story_analysis_id",
                                                       "approved_by", "approved_at", "target_release")},
        })
        return source

    async def link(self, project, story_id, user, selection):
        preview = await self.preview(project, story_id)
        if selection.revision != preview["revision"]:
            raise HTTPException(409, "Story requirements changed. Refresh the coverage check.")
        criterion = next((row for row in preview["criteria"] if row["criterion"] == selection.criterion), None)
        candidate = next((match for match in (criterion or {}).get("matches", [])
                          if match["scenario_id"] == selection.scenario_id
                          and match["approval_digest"] == selection.approval_digest and not match["same_story"]), None)
        if candidate is None:
            raise HTTPException(409, "This scenario is no longer a current approved match. Refresh the coverage check.")

        record = {"project_id": project, "story_id": story_id, "revision": preview["revision"],
                  "criterion": selection.criterion, "scenario_id": candidate["scenario_id"],
                  "source_story_id": candidate["story_id"], "approval_digest": candidate["approval_digest"]}
        identity = digest(record)
        try:
            await self.db["scenario_coverage_links"].insert_one({
                "_id": identity, **record, "linked_by": str(user.get("_id") or user["email"]),
                "linked_at": datetime.now(timezone.utc).isoformat(),
            })
        except DuplicateKeyError:
            pass
        return await self.preview(project, story_id)
