from app.services.prompt_registry_service import get_active as get_active_prompt
from fastapi import APIRouter, HTTPException, Depends, Query
from typing import List, Optional, Annotated
from datetime import datetime, timezone

from app.db.connection import db
from app.models.scenario_model import (
    ScenarioCreate,
    ScenarioUpdate,
    ScenarioResponse,
    ScenarioGenerationResponse,
    ScenarioGenerationSummary,
)
from app.routes.auth_routes import get_current_user
from app.utils.subscription_dependency import subscription_required
from app.services.story_service import get_next_sequence
from app.services.subscription_services import get_subscription, increment_usage
from app.services.resource_quota import ResourceQuota

from app.ai.scenario_prompts import (
    build_scenario_prompt_from_story,
    build_scenario_prompt_from_recording,
)

from app.services.ai.scenario_generator import generate_scenarios_from_prompt
from app.services.ai.ai_configuration_service import public_error
from app.services.ai.base_provider import LLMProviderError
from app.services.ai.ai_usage_policy import AIUsageError
from app.services.knowledge_test_design import KnowledgeTestDesign
from app.models.test_design import ScenarioIntent
from pydantic import BaseModel, Field, ValidationError
from app.services.subscription_services import decrement_usage
from app.utils.feature_flags import feature_required
from app.utils.project_authorization import require_project_member
from app.config import settings
from app.services.scenario_coverage import ScenarioCoverage

# ------------------------------------------------------
# Router Setup
# ------------------------------------------------------
router = APIRouter(prefix="/scenarios", tags=["Scenarios"])


class ScenarioCoverageSelection(BaseModel):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    criterion: str = Field(min_length=1)
    scenario_id: str = Field(min_length=1, max_length=80)
    approval_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.get("/coverage", dependencies=[Depends(feature_required("story_management", "product_knowledge", "story_analysis"))])
async def scenario_coverage(project_id: str, story_id: str, current_user=Depends(get_current_user)):
    await require_project_member(project_id, current_user)
    return await ScenarioCoverage(db).preview(project_id, story_id)


@router.post("/coverage", dependencies=[Depends(feature_required("story_management", "product_knowledge", "story_analysis"))])
async def link_scenario_coverage(
    project_id: str, story_id: str, selection: ScenarioCoverageSelection, current_user=Depends(get_current_user),
):
    await require_project_member(project_id, current_user)
    return await ScenarioCoverage(db).link(project_id, story_id, current_user, selection)


# ------------------------------------------------------
# STEP NORMALIZATION HELPERS
# ------------------------------------------------------
def normalize_step_dict(raw: dict, idx: int) -> dict:
    """
    Normalize any raw step into canonical scenario step shape:
    {
        "step_id": "STEP001",
        "category": "General",
        "action": "...",
        "expected": "..."
    }
    """

    if isinstance(raw, dict):
        return {
            "step_id": raw.get("step_id", f"STEP{idx:03d}"),
            "category": raw.get("category", "General"),
            "action": raw.get("action", raw.get("description", "Undefined action")),
            "expected": raw.get("expected", "No expected result"),
        }

    # Strings / other types fallback
    return {
        "step_id": f"STEP{idx:03d}",
        "category": "General",
        "action": str(raw),
        "expected": "No expected result",
    }


def _build_scenario_response(doc: dict) -> ScenarioResponse:
    steps_raw = doc.get("steps", []) or []

    normalized_steps = [
        normalize_step_dict(step_raw, idx)
        for idx, step_raw in enumerate(steps_raw, start=1)
    ]

    return ScenarioResponse(
        scenario_id=doc["scenario_id"],
        story_id=doc["story_id"],
        project_id=doc["project_id"],
        title=doc["title"],
        description=doc.get("description", ""),
        **{key: doc[key] for key in ("spec_kind", "purpose", "role", "coverage_type", "expected_outcome", "preconditions",
                                   "acceptance_criteria_refs", "rule_references", "knowledge_version_id", "story_analysis_id", "requirements_context_id", "requirements_context_digest", "design_basis", "target_release", "criteria_basis", "requirements_review_required", "requirements_review_release") if key in doc},
        steps=normalized_steps,
        status=doc.get("status", "pending"),
        complexity=doc.get("complexity", ""),
        created_by=doc.get("created_by", ""),
        created_at=doc.get("created_at", ""),
        approved_by=doc.get("approved_by") if doc.get("approved") else None,
        rejected_by=doc.get("rejected_by") if doc.get("status") == "rejected" and not doc.get("approved") else None,
        generated_by_agent=str(doc.get("generated_by_agent")) if doc.get("generated_by_agent") else None,
        # If your ScenarioResponse has this field it will be filled, otherwise ignored.
        approved=doc.get("approved", False),
    )


# -------------------------------------------------------------------
# 1. CREATE SCENARIO (manual)
# -------------------------------------------------------------------
@router.post("", response_model=ScenarioResponse, include_in_schema=False)
@router.post("/", response_model=ScenarioResponse)
async def create_scenario(
    scenario: ScenarioCreate,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("scenarios")),
):
    """
    Manual scenario creation.
    """
    try:
        user_email = current_user["email"]

        story = await db["stories"].find_one(
            {"story_id": scenario.story_id, "created_by": user_email}
        )
        if not story:
            raise HTTPException(404, "Story not found or access denied.")

        scenario_id = await get_next_sequence("scenario_id", "SC")
        agent_name = (
            story.get("agent_identities", {})
            .get("scenario_builder", "Scenario Builder")
        )

        # Normalize incoming steps (if any)
        normalized_steps = [
            normalize_step_dict(step.model_dump(), idx)
            for idx, step in enumerate(scenario.steps or [], start=1)
        ]

        doc = {
            "scenario_id": scenario_id,
            "story_id": scenario.story_id,
            "project_id": story["project_id"],
            "title": scenario.title,
            "description": scenario.description,
            "steps": normalized_steps,
            "status": "pending",
            "complexity": scenario.complexity,
            "generated_by_agent": agent_name,
            "created_by": user_email,
            "created_at": datetime.now(timezone.utc).isoformat(),
            # new flag for approval flow
            "approved": False,
        }

        await require_project_member(story["project_id"], current_user)
        if settings.features.product_knowledge:
            context = await KnowledgeTestDesign(db).knowledge.generation_context(story["project_id"], story["story_id"])
            try:
                intent = ScenarioIntent(title=scenario.title, description=scenario.description or "",
                    purpose=scenario.purpose or scenario.description or scenario.title, role=scenario.role,
                    coverage_type=scenario.coverage_type or "happy_path", preconditions=scenario.preconditions,
                    expected_outcome=scenario.expected_outcome or "",
                    acceptance_criteria_refs=scenario.acceptance_criteria_refs or [story["acceptance_criteria"]],
                    rule_references=scenario.rule_references)
            except ValidationError:
                raise HTTPException(422, "Complete the scenario intent and explicit expected outcome.") from None
            KnowledgeTestDesign.references(intent, story, context["knowledge"])
            doc.update({**intent.model_dump(), "steps": [], "spec_kind": "coverage-intent-v1",
                        "knowledge_version_id": context["knowledge"]["version_id"],
                        "story_analysis_id": context["analysis"]["analysis_id"],
                            **{key:context[key] for key in ("requirements_context_id","requirements_context_digest","design_basis","target_release","criteria_basis") if key in context}})

        quota = ResourceQuota(db)
        async with quota.admission(current_user, story["project_id"], "scenarios", 1,
                scenario.complexity or "basic", source=scenario.story_id) as reservation:
            doc = await quota.persist(reservation, doc, 0)
            return _build_scenario_response(doc)

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Scenario could not be created.") from None


# -------------------------------------------------------------------
# 2. LIST SCENARIOS for a story
# -------------------------------------------------------------------
@router.get("", response_model=List[ScenarioResponse], include_in_schema=False)
@router.get("/", response_model=List[ScenarioResponse])
async def list_scenarios(
    story_id: str = Query(...),
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("scenarios")),
):
    user_email = current_user["email"]

    story = await db["stories"].find_one({"story_id": story_id, "created_by": user_email})
    if not story:
        raise HTTPException(404, "Story not found or access denied.")

    cursor = db["scenarios"].find({"story_id": story_id})
    results = []
    async for doc in cursor:
        results.append(_build_scenario_response(doc))
    return results


# -------------------------------------------------------------------
# 3. PROJECT OVERVIEW AND SINGLE SCENARIO
# -------------------------------------------------------------------
@router.get("/project-list", response_model=List[ScenarioResponse],
            dependencies=[Depends(feature_required("scenario_generation"))])
async def project_scenarios(
    project_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_user=Depends(get_current_user),
):
    await require_project_member(project_id, current_user)
    cursor = db["scenarios"].find({"project_id": project_id}).sort("scenario_id", 1).skip(skip).limit(limit)
    return [_build_scenario_response(doc) async for doc in cursor]


@router.get("/project-overview")
async def project_scenario_overview(
    project_id: str,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("scenarios")),
):
    await require_project_member(project_id, current_user)
    # Match the Stories screen's owner scope and bound the overview payload.
    story_ids = await db["stories"].distinct(
        "story_id", {"project_id": project_id, "created_by": current_user["email"]}
    )
    if not story_ids:
        return {"total": 0, "recent": []}
    summaries = await db["scenarios"].aggregate([
        {"$match": {"project_id": project_id, "story_id": {"$in": story_ids}}},
        {"$facet": {
            "count": [{"$count": "total"}],
            "recent": [
                {"$sort": {"created_at": -1, "_id": -1}},
                {"$limit": 5},
                {"$project": {"_id": 0, "scenario_id": 1, "story_id": 1, "title": 1,
                              "approved": 1, "complexity": 1}},
            ],
        }},
    ]).to_list(1)
    summary = summaries[0] if summaries else {"count": [], "recent": []}
    return {"total": summary["count"][0]["total"] if summary["count"] else 0, "recent": summary["recent"]}


@router.get("/{scenario_id}", response_model=ScenarioResponse)
async def get_scenario(
    scenario_id: str,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("scenarios")),
):
    doc = await db["scenarios"].find_one(
        {"scenario_id": scenario_id, "created_by": current_user["email"]}
    )
    if not doc:
        raise HTTPException(404, "Scenario not found.")
    return _build_scenario_response(doc)


# -------------------------------------------------------------------
# 4. UPDATE SCENARIO (includes approval + step normalization)
# -------------------------------------------------------------------
@router.patch("/{scenario_id}", response_model=ScenarioResponse)
async def update_scenario(
    scenario_id: str,
    update: ScenarioUpdate,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("scenarios")),
):
    email = current_user["email"]

    existing = await db["scenarios"].find_one(
        {"scenario_id": scenario_id, "created_by": email}
    )
    if not existing:
        raise HTTPException(404, "Scenario not found or access denied.")

    await require_project_member(existing["project_id"], current_user)

    update_data = {k: v for k, v in update.model_dump(exclude_unset=True).items() if v is not None}
    if existing.get("spec_kind") == "coverage-intent-v1" and update_data.get("approved"):
        raise HTTPException(409, "Use the approval operation to validate current knowledge and story context.")

    # Preserve existing approval flag if not explicitly updated
    if "approved" not in update_data:
        update_data["approved"] = existing.get("approved", False)

    if any(field in update_data for field in ("title", "description", "steps", "purpose", "role", "coverage_type", "expected_outcome", "preconditions", "acceptance_criteria_refs", "rule_references")):
        update_data["approved"] = False
        if existing.get("status") == "rejected" and "status" not in update_data:
            update_data["status"] = "pending"

    if update_data.get("status") == "rejected":
        update_data.update(approved=False, approved_by=None, rejected_by=email)
    elif update_data["approved"] and not existing.get("approved"):
        update_data.update(approved_by=email, rejected_by=None)
        if existing.get("status") == "rejected" and "status" not in update_data:
            update_data["status"] = "pending"
    elif not update_data["approved"]:
        update_data["approved_by"] = None
    if "status" in update_data and update_data["status"] != "rejected":
        update_data["rejected_by"] = None

    # Normalize steps if updated
    if "steps" in update_data and update_data["steps"] is not None:
        update_data["steps"] = [
            normalize_step_dict(step, idx)
            for idx, step in enumerate(update_data["steps"], start=1)
        ]

    result = await db["scenarios"].update_one(
        {"scenario_id": scenario_id, "created_by": email},
        {"$set": update_data},
    )

    if result.matched_count == 0:
        raise HTTPException(404, "Scenario not found or access denied.")

    updated = await db["scenarios"].find_one(
        {"scenario_id": scenario_id, "created_by": email}
    )

    return _build_scenario_response(updated)


# -------------------------------------------------------------------
# 5. DELETE SCENARIO
# -------------------------------------------------------------------
# @router.delete("/{scenario_id}")
# async def delete_scenario(
#     scenario_id: str,
#     current_user=Depends(get_current_user),
#     _: None = Depends(subscription_required("scenarios")),
# ):
#     res = await db["scenarios"].delete_one(
#         {"scenario_id": scenario_id, "created_by": current_user["email"]}
#     )
#     if res.deleted_count == 0:
#         raise HTTPException(404, "Scenario not found.")
#     return {"message": "Scenario deleted"}




@router.delete("/{scenario_id}")
async def delete_scenario(scenario_id: str, current_user=Depends(get_current_user)):
    user_email = current_user["email"]

    existing = await db["scenarios"].find_one({"scenario_id": scenario_id, "created_by": user_email})
    if not existing:
        raise HTTPException(404, "Scenario not found or access denied")
    await require_project_member(existing["project_id"], current_user)
    scope = {"project_id": existing["project_id"], "scenario_id": scenario_id}
    for collection in ("testcases", "approved_visual_tests", "visual_test_spec_versions", "executions"):
        if await db[collection].find_one(scope):
            raise HTTPException(409, "This scenario has dependent tests, approvals or history and cannot be deleted.")

    result = await db["scenarios"].delete_one({
        "scenario_id": scenario_id,
        "created_by": user_email
    })

    if result.deleted_count == 0:
        raise HTTPException(404, "Scenario not found or access denied")

    # FIX: decrement usage
    await decrement_usage(user_email, "scenarios_used")

    return {"ok": True, "message": "Scenario deleted"}


# -------------------------------------------------------------------
# 6. AI SCENARIO GENERATION (Story only)
# -------------------------------------------------------------------
@router.post(
    "/generate-from-story", response_model=ScenarioGenerationResponse,
    dependencies=[Depends(feature_required("story_management"))],
)
async def generate_scenarios_from_story(
    story_id: str = Query(...),
    count: int = Query(3, ge=1, le=20),
    complexity: str = Query("basic"),
    request_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    requirements_context_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    approved_story: Annotated[bool, Query()] = False,
    project_id: Annotated[str | None, Query()] = None,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("ai_generation")),
):
    try:
        user = current_user
        email = user["email"]
        user_id = user.get("_id") or email

        if project_id and approved_story:
            await require_project_member(project_id, current_user)
            story = await db["stories"].find_one({"story_id": story_id, "project_id": project_id})
        else:
            story = await db["stories"].find_one({"story_id": story_id, "created_by": email})
        if not story:
            raise HTTPException(404, "Story not found.")

        sub = await get_subscription(user_id)

        if not (project_id and approved_story):
            await require_project_member(story["project_id"], current_user)
        existing = await db["scenarios"].count_documents({"created_by": email})
        if sub.get("billing_scope") == "ACCOUNT":
            existing = sub["usage"].get("scenarios_used", 0)
        max_scen = sub["limits"]["scenarios_limit"]
        rem_scen = None if max_scen is None else max(max_scen - existing, 0)
        ai_used = sub["usage"]["ai_gen_used"]
        ai_lim = sub["limits"]["ai_gen_limit"]
        rem_ai = None if ai_lim is None or sub.get("ai_allowance_version") == 1 else max(ai_lim - ai_used, 0)
        knowledge_mode = settings.features.product_knowledge
        allowed = count if rem_scen is None else min(count, rem_scen)
        if not knowledge_mode and sub.get("billing_scope") != "ACCOUNT" and rem_ai is not None:
            allowed = min(allowed, rem_ai)
        if allowed <= 0 or rem_ai == 0:
            return ScenarioGenerationResponse(scenarios=[], summary=ScenarioGenerationSummary(
                message="Scenario or AI allowance is exhausted.", requested_count=count, allowed_count=0, generated_count=0,
                remaining_ai_generations=rem_ai, remaining_scenario_slots=rem_scen, plan=sub["plan"]))

        project = await db["projects"].find_one(
            {"project_id": story["project_id"]}
        )
        agent = project.get("agent_identities", {}).get(
            "scenario_builder", "Scenario Builder"
        )

        quota = ResourceQuota(db)
        async with quota.admission(current_user, story["project_id"], "scenarios", allowed, complexity,
                request_id=request_id, source=story_id) as reservation:
            allowed = reservation["capacity"]
            context = None
            if (requirements_context_id or approved_story) and not knowledge_mode:
                raise HTTPException(409,"Requirements contexts require knowledge and analysis features; no legacy fallback.")
            if knowledge_mode:
                ai_list, context = await KnowledgeTestDesign(db).scenarios(story["project_id"], current_user, story, allowed, complexity, requirements_context_id=requirements_context_id, approved_story=approved_story)
                if not ai_list:
                    return ScenarioGenerationResponse(scenarios=[], summary=ScenarioGenerationSummary(
                        message="All acceptance criteria already have approved scenario coverage.",
                        requested_count=count, allowed_count=0, generated_count=0,
                        remaining_ai_generations=rem_ai, remaining_scenario_slots=rem_scen, plan=sub["plan"]))
            else:
                resolved_prompt = await get_active_prompt("LEGACY_STORY_SCENARIOS", database=db)
                prompt = build_scenario_prompt_from_story(agent, story, allowed, complexity, template=resolved_prompt["system_prompt"])
                ai_list = (await generate_scenarios_from_prompt(story["project_id"], prompt,
                    prompt_key=resolved_prompt["prompt_key"], prompt_version=str(resolved_prompt["resolved_version"]),
                    **({"user": current_user} if sub.get("billing_scope") == "ACCOUNT" else {})))[:allowed]

            created = []

            for index, item in enumerate(ai_list):
                scenario_id = await get_next_sequence("scenario_id", "SC")

                raw_steps = item.get("steps", [])
                normalized_steps = [
                    normalize_step_dict(step, i)
                    for i, step in enumerate(raw_steps, start=1)
                ]

                doc = {
                    "scenario_id": scenario_id,
                    **({"prompt_key": resolved_prompt["prompt_key"], "prompt_version": str(resolved_prompt["resolved_version"])} if not knowledge_mode else {}),
                    "story_id": story_id,
                    "project_id": story["project_id"],
                    "title": item["title"],
                    "description": item.get("description", ""),
                    "steps": normalized_steps,
                    "status": "pending",
                    "complexity": complexity,
                    "created_by": email,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "approved": False,
                    "generated_by_agent": agent,
                }

                if context:
                    doc.update({**item, "spec_kind": "coverage-intent-v1", "steps": [],
                                "knowledge_version_id": context["knowledge"]["version_id"],
                                "story_analysis_id": context["analysis"]["analysis_id"],
                                **{key:context[key] for key in ("requirements_context_id","requirements_context_digest","design_basis","target_release","criteria_basis") if key in context}})

                doc = await quota.persist(reservation, doc, index)

                created.append(_build_scenario_response(doc))

                if not knowledge_mode and sub.get("billing_scope") != "ACCOUNT":
                    await increment_usage(user_id, "ai_gen_used")

            actual = len(created)
            spent = 1 if knowledge_mode or sub.get("billing_scope") == "ACCOUNT" else actual
            return ScenarioGenerationResponse(scenarios=created, summary=ScenarioGenerationSummary(
                message=f"{actual} of {count} requested scenarios generated (allowed {allowed}).",
                requested_count=count, allowed_count=allowed, generated_count=actual,
                remaining_ai_generations=None if rem_ai is None else max(rem_ai - spent, 0),
                remaining_scenario_slots=None if rem_scen is None else max(rem_scen - actual, 0), plan=sub["plan"]))

    except AIUsageError as exc:
        raise HTTPException(exc.status_code, exc.public_detail()) from None
    except LLMProviderError as exc:
        raise public_error(exc) from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(500, "Scenario generation could not be completed.") from None


# -------------------------------------------------------------------
# 7. AI SCENARIO GENERATION (Recording + Story)
# -------------------------------------------------------------------
@router.post(
    "/generate-from-recording", response_model=ScenarioGenerationResponse,
    dependencies=[Depends(feature_required("story_management", "recorder"))],
)
async def generate_from_recording(
    story_id: str = Query(...),
    recording_id: str = Query(...),
    count: int = Query(3, ge=1, le=20),
    complexity: str = Query("medium"),
    request_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("ai_generation")),
):
    try:
        user = current_user
        email = user["email"]
        user_id = user.get("_id") or email

        story = await db["stories"].find_one({"story_id": story_id, "created_by": email})
        if not story:
            raise HTTPException(404, "Story not found.")

        recording = await db["recordings"].find_one(
            {"recording_id": recording_id, "created_by": email}
        )
        if not recording:
            raise HTTPException(404, "Recording not found.")

        sub = await get_subscription(user_id)

        total_existing = await db["scenarios"].count_documents({"created_by": email})
        if sub.get("billing_scope") == "ACCOUNT":
            total_existing = sub["usage"].get("scenarios_used", 0)
        max_scen = sub["limits"]["scenarios_limit"]
        rem_scen = None if max_scen is None else max(max_scen - total_existing, 0)

        ai_used = sub["usage"]["ai_gen_used"]
        ai_lim = sub["limits"]["ai_gen_limit"]
        rem_ai = None if ai_lim is None or sub.get("ai_allowance_version") == 1 else max(ai_lim - ai_used, 0)

        allowed = count if rem_scen is None else min(count, rem_scen)
        if sub.get("billing_scope") != "ACCOUNT" and rem_ai is not None:
            allowed = min(allowed, rem_ai)
        if rem_ai == 0:
            allowed = 0
        if allowed <= 0:
            return ScenarioGenerationResponse(
                scenarios=[],
                summary=ScenarioGenerationSummary(
                    message="No remaining AI generations.",
                    remaining_ai_generations=rem_ai,
                    remaining_scenario_slots=rem_scen,
                    plan=sub["plan"],
                ),
            )

        project = await db["projects"].find_one(
            {"project_id": story["project_id"]}
        )
        agent_name = project.get("agent_identities", {}).get(
            "scenario_builder", "Scenario Builder"
        )

        quota = ResourceQuota(db)
        async with quota.admission(current_user, story["project_id"], "scenarios", allowed, complexity,
                request_id=request_id, source=[story_id, recording_id]) as reservation:
            allowed = reservation["capacity"]
            resolved_prompt = await get_active_prompt("LEGACY_RECORDING_SCENARIOS", database=db)
            prompt = build_scenario_prompt_from_recording(
                agent_name, story, recording, allowed, complexity, template=resolved_prompt["system_prompt"]
            )
            ai_result = await generate_scenarios_from_prompt(story["project_id"], prompt,
                prompt_key=resolved_prompt["prompt_key"], prompt_version=str(resolved_prompt["resolved_version"]),
                **({"user": current_user} if sub.get("billing_scope") == "ACCOUNT" else {}))

            created_docs = []
            ai_result = ai_result[:allowed]

            for index, item in enumerate(ai_result):
                scenario_id = await get_next_sequence("scenario_id", "SC")

                raw_steps = item.get("steps", [])
                normalized_steps = [
                    normalize_step_dict(step, i)
                    for i, step in enumerate(raw_steps, start=1)
                ]

                doc = {
                    "scenario_id": scenario_id,
                    "prompt_key": resolved_prompt["prompt_key"], "prompt_version": str(resolved_prompt["resolved_version"]),
                    "story_id": story_id,
                    "project_id": story["project_id"],
                    "title": item["title"],
                    "description": item.get("description", ""),
                    "steps": normalized_steps,
                    "status": "pending",
                    "complexity": complexity,
                    "created_by": email,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "generated_by_agent": agent_name,
                    "approved": False,
                }

                doc = await quota.persist(reservation, doc, index)
                created_docs.append(_build_scenario_response(doc))

                if sub.get("billing_scope") != "ACCOUNT":
                    await increment_usage(user_id, "ai_gen_used")

            return ScenarioGenerationResponse(
                scenarios=created_docs,
                summary=ScenarioGenerationSummary(
                    message=f"{allowed} scenarios generated from recording.",
                    remaining_ai_generations=None if rem_ai is None else max(rem_ai - (1 if sub.get("billing_scope") == "ACCOUNT" else len(created_docs)), 0),
                    remaining_scenario_slots=None if rem_scen is None else max(rem_scen - len(created_docs), 0),
                    plan=sub["plan"],
                ),
            )

    except HTTPException:
        raise
    except AIUsageError as exc:
        raise HTTPException(exc.status_code, exc.public_detail()) from None
    except LLMProviderError as exc:
        raise public_error(exc) from None
    except Exception:
        raise HTTPException(500, "Scenario generation could not be completed.") from None


# ------------------------------------------------------
# 8. APPROVE SCENARIO
# ------------------------------------------------------
@router.put("/{scenario_id}/approve", response_model=ScenarioResponse)
async def approve_scenario(
    scenario_id: str,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("scenarios")),
):
    user_email = current_user["email"]

    scenario = await db["scenarios"].find_one(
        {"scenario_id": scenario_id, "created_by": user_email}
    )
    if not scenario:
        raise HTTPException(404, "Scenario not found.")

    await require_project_member(scenario["project_id"], current_user)
    if scenario.get("spec_kind") == "coverage-intent-v1":
        context = await KnowledgeTestDesign(db).knowledge.generation_context(scenario["project_id"], scenario["story_id"], scenario.get("requirements_context_id"))
        if (scenario.get("requirements_context_id") != context.get("requirements_context_id")
                or scenario.get("requirements_context_digest") != context.get("requirements_context_digest")
                or scenario.get("knowledge_version_id") != context["knowledge"]["version_id"]
                or scenario.get("story_analysis_id") != context["analysis"]["analysis_id"]):
            raise HTTPException(409, "Knowledge or story analysis changed. Create a successor scenario.")
        try:
            intent = ScenarioIntent(**{key: scenario.get(key) for key in ScenarioIntent.model_fields})
        except ValidationError:
            raise HTTPException(422, "Complete the scenario intent and expected outcome before approval.") from None
        story = context.get("requirements_story") or await KnowledgeTestDesign(db).knowledge.story(scenario["project_id"], scenario["story_id"])
        KnowledgeTestDesign.references(intent, story, context["knowledge"])
    scope = {"scenario_id": scenario_id, "project_id": scenario["project_id"], "created_by": user_email}
    decision = {"approved": True, "approved_by": user_email, "rejected_by": None,
                "approved_at": datetime.now(timezone.utc).isoformat()}
    if scenario.get("status") == "rejected":
        decision["status"] = "pending"
    await db["scenarios"].update_one(
        {**scope, "approved": {"$ne": True}},
        {"$set": decision},
    )

    updated = await db["scenarios"].find_one(scope)
    if not updated:
        raise HTTPException(404, "Scenario not found.")
    return _build_scenario_response(updated)


# ------------------------------------------------------
# 9. UNAPPROVE SCENARIO
# ------------------------------------------------------
@router.put("/{scenario_id}/unapprove", response_model=ScenarioResponse)
async def unapprove_scenario(
    scenario_id: str,
    current_user=Depends(get_current_user),
    _: None = Depends(subscription_required("scenarios")),
):
    user_email = current_user["email"]

    scenario = await db["scenarios"].find_one(
        {"scenario_id": scenario_id, "created_by": user_email}
    )
    if not scenario:
        raise HTTPException(404, "Scenario not found.")

    await require_project_member(scenario["project_id"], current_user)
    scope = {"scenario_id": scenario_id, "project_id": scenario["project_id"], "created_by": user_email}
    await db["scenarios"].update_one(
        scope,
        {"$set": {"approved": False, "approved_by": None}},
    )

    updated = await db["scenarios"].find_one(scope)
    if not updated:
        raise HTTPException(404, "Scenario not found.")
    return _build_scenario_response(updated)
