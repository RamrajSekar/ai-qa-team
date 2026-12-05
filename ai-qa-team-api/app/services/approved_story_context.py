"""Pin existing story authority for design; never create another approval."""
from uuid import NAMESPACE_URL, uuid5
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from app.services.approved_visual_run import digest
from app.services.product_knowledge import ProductKnowledge
from app.services.business_flows import sourced_flows
from app.services.story_requirements import requirements_digest, story_matches, story_snapshot
from app.utils.feature_flags import require_features


class ApprovedStoryContext:
    def __init__(self, database):
        self.db = database
        self.knowledge = ProductKnowledge(database)

    async def capture(self, project, story_id):
        require_features("product_knowledge", "story_analysis")
        from app.services.story_knowledge_review import StoryKnowledgeReview
        story_record = await self.knowledge.review_story(project, story_id)
        story = story_snapshot(story_record)
        from app.services.manual_story_review import ManualStoryReview
        raw = await self.db["story_analyses"].find_one({"project_id": project, "story_id": story_id},
                                                     sort=[("created_at", -1), ("_id", -1)])
        manual = await ManualStoryReview(self.db).current(project, story_record, raw)
        knowledge = await self.knowledge.active(project)
        if manual:
            context={"knowledge":await self.flow_guidance(project, knowledge),
                "analysis":{"analysis_id":None,"analysis_mode":"manual_review","status":"not_analyzed"},
                "requirements_story":{**story,"acceptance_criteria":story.get("acceptance_criteria") or story.get("description") or ""},
                "design_basis":"approved_story_only","criteria_basis":"manually_reviewed_story_requirements",
                "target_release":"Current","approved_requirement_changes":[],"story_approval":{"kind":"manual_review",**manual},
                "independent_knowledge_validation":False,"excluded_knowledge_rules":[],
                "requirements_policy":"Generate story-only drafts within the manually approved story and scenario scope. Use applicable Business Flows as procedure guidance. Approved story expectations take precedence. Drafts require explicit human review."}
            fingerprint=digest(context)
            identity=uuid5(NAMESPACE_URL,f"approved-story:{project}:{story_id}:{fingerprint}").hex
            return identity,fingerprint,context
        if not raw:
            raise HTTPException(409, "Review and approve the story before generating scenarios.")
        if not story_matches(raw, story_record):
            raise HTTPException(409, "Story changed. Review the updated story before generation.")
        reviews = StoryKnowledgeReview(self.db)
        explicit = (await reviews.review_states(project, [story_record])).get(story_id)
        changes = []
        if explicit and explicit["state"] == "approved":
            manifest = await reviews.row(project, story_id, explicit["review_id"])
            # A future release receipt alone does not activate its requirements.
            reconciled = await self.db["requirement_contexts"].find_one({
                "_id": "story_change_reconciled:" + explicit["review_id"], "project_id": project})
            if (not knowledge or not await self.knowledge.only_supplemental_additions(
                    project, story_id, manifest["knowledge_version_id"], knowledge)
                    or not reconciled or manifest["analysis_id"] != raw["analysis_id"]
                    or manifest["analysis_digest"] != digest(raw)):
                raise HTTPException(409, "Knowledge changed or the approved change is not active. Review the current story context.")
            authority = {"kind": "story_change", **explicit, "content_digest": manifest["content_digest"]}
            changes = manifest["changes"]
        else:
            if (raw.get("status") != "reviewed" or ManualStoryReview.blocked(raw)
                    or await self.knowledge.review_is_stale(project, raw, story_record, knowledge)):
                raise HTTPException(409, "Review the current story context before generating scenarios.")
            authority = {"kind": "story_review", "analysis_id": raw["analysis_id"],
                "approved_by": raw.get("reviewed_by"), "approved_by_name": raw.get("reviewed_by_name"),
                "approved_at": raw.get("reviewed_at"), "analysis_digest": digest(raw)}
        # Same-story proposals are excluded, never used to validate themselves.
        # A story-only review must not silently acquire knowledge validation.
        if raw.get("analysis_mode", "knowledge_aware") == "knowledge_aware" and knowledge:
            eligible, excluded = await self.knowledge.analysis_knowledge(project, story_id, knowledge)
            used = eligible["claims"]
        else:
            used, excluded = [], []
        basis = "approved_story_with_knowledge" if used else "approved_story_only"
        pinned = {"version_id": (knowledge or {}).get("version_id"), "claims": used,
                  "content_digest": digest(used)} if basis == "approved_story_with_knowledge" else await self.flow_guidance(project, knowledge)
        if not pinned["version_id"]:
            pinned["version_id"] = (knowledge or {}).get("version_id")
        context = {"knowledge": pinned, "analysis": self.knowledge.public(raw),
            "requirements_story": {**story,"acceptance_criteria":story.get("acceptance_criteria") or story.get("description") or ""}, "design_basis": basis,
            "criteria_basis": "approved_story_requirements", "target_release": "Current",
            "approved_requirement_changes": changes, "story_approval": authority,
            "independent_knowledge_validation": bool(used) and not excluded and not changes
                and raw.get("knowledge_version_id") == pinned["version_id"], "excluded_knowledge_rules": excluded,
            "requirements_policy": "Generate within this approved story and scenario scope. Use matching Business Flows for procedure guidance. Approved story expectations take precedence over flow details. Human-approved changes override the specifically superseded rules. Flag missing facts or inconsistent guidance for review."}
        # Pin the whole approved knowledge head even when all rules were excluded.
        fingerprint = digest({"story": story, "analysis": raw, "authority": authority,
            "knowledge_version": (knowledge or {}).get("version_id"),
            "knowledge_digest": (knowledge or {}).get("content_digest"), "context": context})
        identity = uuid5(NAMESPACE_URL, f"approved-story:{project}:{story_id}:{fingerprint}").hex
        return identity, fingerprint, context

    async def flow_guidance(self, project, knowledge):
        flows = await sourced_flows(self.knowledge, project, knowledge)
        claims = [claim for claim in (knowledge or {}).get("claims", []) if claim["claim_id"] in flows]
        return {"version_id": knowledge["version_id"] if claims else None, "claims": claims,
                "content_digest": digest(claims)}

    async def prepare(self, project, story):
        identity, fingerprint, context = await self.capture(project, story)
        document = {"_id": identity, "record_type": "approved_story_generation", "project_id": project,
            "story_id": story, "fingerprint": fingerprint, "context": context}
        document["content_digest"] = digest(document)
        try:
            await self.db["requirement_contexts"].insert_one(document)
        except DuplicateKeyError:
            pass
        return await self.resolve(project, story, identity)

    async def resolve(self, project, story, identity):
        row = await self.db["requirement_contexts"].find_one({"_id": identity, "project_id": project,
            "story_id": story, "record_type": "approved_story_generation"})
        if not row or digest({k: v for k, v in row.items() if k != "content_digest"}) != row.get("content_digest"):
            raise HTTPException(409, "Approved story context integrity check failed.")
        current_id, fingerprint, current = await self.capture(project, story)
        if current_id != identity or fingerprint != row["fingerprint"]:
            pinned = row["context"]
            authority_fields = ("analysis", "story_approval", "criteria_basis",
                                "target_release", "approved_requirement_changes")
            current_claims = {claim["claim_id"]: claim for claim in current["knowledge"]["claims"]}
            # Manual reviews pin optional flow guidance only, never the project's
            # unrelated requirements. Keep the previously pinned steps usable.
            retained_manual_flows = (
                pinned["story_approval"]["kind"] == "manual_review"
                and all(current_claims.get(claim["claim_id"]) == claim for claim in pinned["knowledge"]["claims"])
            )
            unchanged = (
                all(pinned[key] == current[key] for key in authority_fields)
                and requirements_digest(pinned["requirements_story"]) == requirements_digest(current["requirements_story"])
                and (retained_manual_flows or pinned["knowledge"] == current["knowledge"]
                     or await self.knowledge.only_supplemental_additions(
                         project, story, pinned["knowledge"]["version_id"], await self.knowledge.active(project)))
            )
            if not unchanged:
                raise HTTPException(409, "Approved story context changed. Review a successor design before continuing.")
        return {**row["context"], "requirements_context_id": identity,
                "requirements_context_digest": row["content_digest"]}
