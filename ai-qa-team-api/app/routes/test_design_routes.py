from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from app.db.connection import db
from app.config import settings
from app.models.test_design_review import ReviewedTestCase, TestDesignDraft
from app.routes.approved_visual_runs import actor_id, require_development
from app.services.automation_preview import LOGIN_URL, orangehrm_preview
from app.services.generated_case_readiness import step_replacements
from app.services.orangehrm_automation import OrangeHRMRuns, RunSelection
from app.services.test_design_review import TestDesignReview
from app.services.project_actions import supported_wording
from app.services.project_browser_plan import available, compile_case, enabled_action_library, require_available, target_host
from app.utils.auth_dependency import get_current_user
from app.utils.feature_flags import feature_required
from app.utils.project_authorization import require_project_member, require_project_admin
from app.utils.safe_validation_route import SafeValidationRoute

CaseId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
VersionId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
router = APIRouter(prefix="/projects/{project_id}/test-design", tags=["Test design review"], route_class=SafeValidationRoute,
    dependencies=[Depends(feature_required("test_generation"))])


@router.get("/cases/{testcase_id}")
async def state(project_id: str, testcase_id: CaseId, response: Response, user=Depends(get_current_user)):
    _, membership = await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    result = await TestDesignReview(db).state(project_id, testcase_id)
    result["approval_policy"] = {"admin_only": settings.features.test_design_admin_review,
                                 "can_approve": not settings.features.test_design_admin_review or membership.get("role") == "ADMIN"}
    if available() and not result["archived"]:
        result["automation_wording"] = supported_wording(portable=enabled_action_library() is not None)
    return result


class DraftReadiness(BaseModel):
    case: ReviewedTestCase
    environment_id: str = Field(min_length=1, max_length=128)
    credential_role: str | None = Field(default=None, max_length=128)


@router.post("/cases/{testcase_id}/draft-readiness")
async def draft_readiness(project_id: str, testcase_id: CaseId, payload: DraftReadiness, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    require_available()
    case = await db["testcases"].find_one({"project_id": project_id, "testcase_id": testcase_id, "archived_at": None}, {"_id": 1})
    if not case:
        raise HTTPException(404, "Active test case not found in this project.")
    environment = await db["environments"].find_one({"project_id": project_id, "env_id": payload.environment_id},
        {"base_url": 1, "credentials.role": 1, "credentials.password_configured": 1, "credentials.credential_id": 1})
    if not environment:
        raise HTTPException(404, "Environment not found in this project.")
    role = next((item["role"] for item in environment.get("credentials", [])
                 if item.get("role") == payload.credential_role
                 and item.get("password_configured") and item.get("credential_id")), None)
    url = environment.get("base_url") or ""
    draft = payload.case.model_dump()
    action_library = enabled_action_library()
    plan, issues = compile_case(draft, url, target_host(url), role, action_library=action_library)
    result = {"issues": issues}
    if issues:
        result["replacements"] = step_replacements(draft, plan, issues, action_library=action_library)
    return result


@router.post("/cases/{testcase_id}", status_code=201)
async def create(project_id: str, testcase_id: CaseId, payload: TestDesignDraft, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    actor = actor_id(user)
    return await TestDesignReview(db).create(project_id, testcase_id, actor, payload, actor_name=user.get("name"))


@router.post("/cases/{testcase_id}/{version_id}/approve")
async def approve(project_id: str, testcase_id: CaseId, version_id: VersionId, user=Depends(get_current_user)):
    if settings.features.test_design_admin_review:
        _, membership = await require_project_admin(project_id, user)
    else:
        _, membership = await require_project_member(project_id, user)
    return await TestDesignReview(db).approve(project_id, testcase_id, actor_id(user), version_id,
        actor_name=user.get("name") or actor_id(user), project_role=membership.get("role"))


@router.get("/cases/{testcase_id}/{version_id}/export")
async def export(project_id: str, testcase_id: CaseId, version_id: VersionId, response: Response,
                 format: Literal["json", "text"] = "json", user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return await TestDesignReview(db).export(project_id, testcase_id, version_id, format)


@router.get("/cases/{testcase_id}/automation-preview",
            dependencies=[Depends(feature_required("automation_preview")), Depends(require_development)])
async def preview_automation(project_id: str, testcase_id: CaseId, response: Response,
                             environment_id: Annotated[str, Query(min_length=1, max_length=128)],
                             user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await orangehrm_preview(db, project_id, testcase_id, environment_id)


@router.get("/automation-preview/environments",
            dependencies=[Depends(feature_required("automation_preview")), Depends(require_development)])
async def preview_environments(project_id: str, response: Response, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await db["environments"].find(
        {"project_id": project_id, "base_url": LOGIN_URL, "env_id": {"$type": "string"}},
        {"_id": 0, "env_id": 1, "name": 1, "env_type": 1},
    ).sort("env_id", 1).to_list(100)


@router.get("/automation-preview/environments/{environment_id}/roles",
            dependencies=[Depends(feature_required("orangehrm_automation")), Depends(require_development)])
async def automation_roles(project_id: str, environment_id: CaseId, response: Response, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await OrangeHRMRuns(db).roles(project_id, environment_id)


@router.post("/cases/{testcase_id}/automation-runs", status_code=202,
             dependencies=[Depends(feature_required("orangehrm_automation")), Depends(require_development)])
async def start_automation(project_id: str, testcase_id: CaseId, payload: RunSelection, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    return await OrangeHRMRuns(db).start(project_id, testcase_id, actor_id(user), payload)


@router.get("/cases/{testcase_id}/automation-runs",
            dependencies=[Depends(feature_required("orangehrm_automation")), Depends(require_development)])
async def latest_automation(project_id: str, testcase_id: CaseId, response: Response, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await OrangeHRMRuns(db).latest(project_id, testcase_id)


@router.post("/automation-runs/{run_id}/cancel",
             dependencies=[Depends(feature_required("orangehrm_automation")), Depends(require_development)])
async def cancel_automation(project_id: str, run_id: CaseId, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    return await OrangeHRMRuns(db).cancel(project_id, run_id)
