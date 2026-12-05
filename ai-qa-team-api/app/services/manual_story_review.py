"""Explicit human story approval, separate from AI analysis and knowledge approval."""
from datetime import datetime, timezone
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from app.services.approved_visual_run import digest
from app.services.product_knowledge import ProductKnowledge
from app.services.story_requirements import equivalent_baseline, requirements_digest, story_snapshot
from app.utils.feature_flags import require_features


class ManualStoryReview:
    def __init__(self, database):
        self.db = database
        self.knowledge = ProductKnowledge(database)
        self.rows = database["requirement_contexts"]

    @staticmethod
    def snapshot_digest(story, analysis):
        return digest({"story_requirements": requirements_digest(story), "analysis": analysis})

    @classmethod
    def fingerprints(cls, story, analysis):
        return dict.fromkeys((cls.snapshot_digest(story, analysis),
                              digest({"story": story_snapshot(story), "analysis": analysis}),
                              digest({"story": equivalent_baseline(story), "analysis": analysis})))

    @staticmethod
    def approval_key(project, story, fingerprint):
        return "manual_story_approval:" + digest([project, story["story_id"], fingerprint])

    @staticmethod
    def blocked(analysis):
        if not analysis:
            return False
        resolved = {r["finding_id"] for r in analysis.get("resolutions", [])} if analysis.get("status") == "reviewed" else set()
        return any((f["severity"] == "blocker" or f["category"] == "knowledge_conflict")
                   and f["finding_id"] not in resolved for f in analysis.get("findings", []))

    async def history_blocked(self,project,story):
        scope = {"project_id": project, "story_id": story["story_id"]}
        analyses = self.db["story_analyses"]
        legacy = await analyses.find({**scope, "story_digest": {"$in": [
            digest(story_snapshot(story)), digest(equivalent_baseline(story)),
        ]}}).to_list(1001)
        current = await analyses.find({**scope, "story_requirements_digest": requirements_digest(story)}).to_list(1001)
        if len(legacy) > 1000 or len(current) > 1000:
            raise HTTPException(409, "Story review history exceeds the supported size.")
        return any(self.blocked(row) for row in (*legacy, *current))

    async def snapshot(self, project, story_id):
        require_features("product_knowledge", "story_analysis")
        story = await self.knowledge.review_story(project, story_id)
        analysis = await self.db["story_analyses"].find_one({"project_id": project, "story_id": story_id},
            sort=[("created_at", -1), ("_id", -1)])
        return story, analysis

    @staticmethod
    def verify(row):
        if digest({k: v for k, v in row.items() if k != "content_digest"}) != row.get("content_digest"):
            raise HTTPException(409, "Manual story approval integrity check failed.")
        return {"state": "approved", "basis": "manual_review", "approval_id": row["_id"],
            **{key: row[key] for key in ("approved_by", "approved_by_name", "approved_by_role", "approved_at", "policy", "note")},
            "content_digest": row["content_digest"]}

    async def current(self, project, story, analysis):
        keys = {self.approval_key(project, story, fingerprint): fingerprint for fingerprint in self.fingerprints(story, analysis)}
        rows = await self.rows.find({"_id": {"$in": list(keys)}, "project_id": project, "story_id": story["story_id"],
                                    "record_type": "manual_story_approval"}).to_list(len(keys))
        if not rows or self.blocked(analysis) or await self.history_blocked(project, story):
            return None
        row = min(rows, key=lambda item: item["approved_at"])
        if row["snapshot_digest"] != keys[row["_id"]]:
            raise HTTPException(409, "Manual story approval snapshot mismatch.")
        return self.verify(row)

    async def summaries(self, project, stories, latest):
        keys={}
        for item in stories:
            for fingerprint in self.fingerprints(item, latest.get(item["story_id"])):
                keys[self.approval_key(project, item, fingerprint)] = item
        rows=await self.rows.find({"project_id":project,"record_type":"manual_story_approval","_id":{"$in":list(keys)}}).to_list(len(keys)) if keys else []
        result = {}
        for row in sorted(rows, key=lambda item: item["approved_at"]):
            story = keys[row["_id"]]
            story_id = story["story_id"]
            if story_id not in result and not self.blocked(latest.get(story_id)) and not await self.history_blocked(project, story):
                result[story_id] = self.verify(row)
        return result

    async def readiness(self, project, story_id):
        story, analysis = await self.snapshot(project, story_id)
        return {"story": story_snapshot(story), "snapshot_digest": self.snapshot_digest(story, analysis),
            "blocked": self.blocked(analysis) or await self.history_blocked(project,story), "approval": await self.current(project, story, analysis)}

    async def approve(self, project, story_id, actor, role, payload):
        if role!="ADMIN":raise HTTPException(403,"Project administrator access required")
        story, analysis = await self.snapshot(project, story_id)
        fingerprint = self.snapshot_digest(story, analysis)
        if payload.snapshot_digest not in self.fingerprints(story, analysis):
            raise HTTPException(409, "Story or findings changed. Review the latest story before approval.")
        if self.blocked(analysis) or await self.history_blocked(project,story):
            raise HTTPException(409, "Resolve existing blockers and knowledge conflicts before manual approval.")
        existing = await self.current(project, story, analysis)
        if existing:
            return existing
        row = {"_id": self.approval_key(project, story, fingerprint),
            "project_id": project, "story_id": story_id, "record_type": "manual_story_approval",
            "snapshot_digest": fingerprint, "story_digest": digest(story_snapshot(story)), "story_snapshot": story_snapshot(story),
            "analysis_digest": digest(analysis), "basis": "manual_review", "note": payload.note.strip(),
            "approved_by": str(actor.get("_id") or actor.get("email")),
            "approved_by_name": actor.get("name") or actor.get("full_name") or "Project reviewer",
            "approved_by_role": role, "approved_at": datetime.now(timezone.utc).isoformat(),
            "policy": "project_admin_manual_story_review_v1"}
        row["content_digest"] = digest(row)
        try:
            await self.rows.insert_one(row)
        except DuplicateKeyError:
            pass  # First reviewer wins; repeated/concurrent calls never rewrite attribution.
        latest_story, latest_analysis = await self.snapshot(project, story_id)
        if self.snapshot_digest(latest_story, latest_analysis) != fingerprint:
            raise HTTPException(409, "Inputs changed during approval. Review the latest story.")
        result=await self.current(project, latest_story, latest_analysis)
        if not result:raise HTTPException(409,"Findings changed during approval. Review the latest story.")
        return result
