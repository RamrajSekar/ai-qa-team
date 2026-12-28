from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from app.db.connection import db
from app.models.test_result import CloneExecutionInput, ManualResultInput, ManualExecutionInput
from app.models.approved_visual_run import Contract
from app.routes.approved_visual_runs import actor_id
from app.services.test_results import TestResults
from app.services.automated_executions import EXECUTIONS, AutomationReadinessInput, AutomatedExecutionInput, AutomatedExecutions, ExecutionModeInput, StartExecutionInput, utcnow
from app.services import github_browserstack, project_execution_devices
from app.services.project_browser_plan import available as project_automation_available
from app.services.manual_test_snapshots import IMAGE_FORMATS, MAX_AUTOMATIC_BASE64, MAX_BYTES, MAX_IMAGES, ManualTestSnapshots
from app.utils.auth_dependency import get_current_user
from app.utils.feature_flags import feature_required
from app.utils.project_authorization import require_project_admin, require_project_member
from app.utils.safe_validation_route import SafeValidationRoute
from app.models.attempt_bug import BugLinkInput
from app.services.attempt_bugs import AttemptBugs
from app.services.ai.ai_usage_policy import AIUsageError
from app.services.ai.base_provider import LLMProviderError

CaseId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
router = APIRouter(prefix="/projects/{project_id}/test-results", tags=["Manual test results"], route_class=SafeValidationRoute,
    dependencies=[Depends(feature_required("manual_test_results", "test_generation"))])

RunId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
SnapshotId = Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]
CheckId = Annotated[str, Field(pattern=r"^(step|assertion):[0-9]{1,3}$")]
State = Literal["passed", "failed", "blocked", "needs_review", "not_run"]


class WorkerSnapshot(Contract):
    step: str = Field(pattern=r"^step:[0-9]{1,2}$")
    png: str = Field(min_length=1, max_length=MAX_AUTOMATIC_BASE64)


class GithubBrowserReport(Contract):
    checks: dict[CheckId, State] = Field(max_length=100)
    step_reasons: dict[CheckId, Annotated[str, Field(max_length=50)]] = Field(max_length=50)
    cleanup: bool
    snapshot: WorkerSnapshot | None = None


class BrowserSession(Contract):
    session_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,128}$")


async def github_worker(project_id: str, authorization: Annotated[str | None, Header()] = None):
    return await run_in_threadpool(github_browserstack.verified_run, project_id, authorization)


@router.post("/executions/{execution_id}/github/claim")
async def claim_github_execution(project_id: str, execution_id: RunId, response: Response, run_id=Depends(github_worker)):
    response.headers["Cache-Control"] = "private, no-store"
    return await github_browserstack.claim(db, db[EXECUTIONS], github_browserstack.scope_for(project_id, execution_id), run_id)


@router.post("/executions/{execution_id}/github/session", status_code=204)
async def register_github_browser(project_id: str, execution_id: RunId, payload: BrowserSession, run_id=Depends(github_worker)):
    scope = github_browserstack.scope_for(project_id, execution_id)
    await register_worker_session({**scope, "github_run_id": run_id, "execution_token": run_id}, payload)


async def register_worker_session(scope, payload):
    updated = await db[EXECUTIONS].update_one({**scope,
        "lease_expires_at": {"$gt": utcnow()}, "lifecycle": {"$in": ["running", "cancelling"]},
        "remote_session_id": {"$in": [None, payload.session_id]}}, {"$set": {"remote_session_id": payload.session_id}})
    if not updated.matched_count:
        raise HTTPException(409, "The execution lease expired.")


@router.get("/executions/{execution_id}/github/active", status_code=204)
async def check_github_execution(project_id: str, execution_id: RunId, run_id=Depends(github_worker)):
    scope = github_browserstack.scope_for(project_id, execution_id)
    if not await db[EXECUTIONS].find_one({**scope, "github_run_id": run_id, "execution_token": run_id,
            "lease_expires_at": {"$gt": utcnow()}, "lifecycle": "running"}, {"_id": 1}):
        raise HTTPException(409, "Execution stopped.")


@router.post("/executions/{execution_id}/github/finish", status_code=204)
async def finish_github_execution(project_id: str, execution_id: RunId, payload: GithubBrowserReport,
                                  run_id=Depends(github_worker)):
    await github_browserstack.finish(db, db[EXECUTIONS], github_browserstack.scope_for(project_id, execution_id), run_id, payload)


async def paired_device(project_id: str, env_id: str, authorization: Annotated[str | None, Header()] = None):
    return await project_execution_devices.authenticate(db, project_id, env_id, authorization)


@router.get("/devices/{env_id}/next")
async def next_device_execution(project_id: str, env_id: str, response: Response, device=Depends(paired_device)):
    response.headers["Cache-Control"] = "private, no-store"
    scope = project_execution_devices.scope_for(project_id, env_id, device)
    await github_browserstack.expire(db[EXECUTIONS], scope)
    row = await db[EXECUTIONS].find_one({**scope, "lifecycle": "queued", "lease_expires_at": {"$gt": utcnow()}},
        {"execution_id": 1}, sort=[("queued_at", 1)])
    return {"execution_id": row["execution_id"] if row else None}


@router.post("/devices/{env_id}/executions/{execution_id}/claim")
async def claim_device_execution(project_id: str, env_id: str, execution_id: RunId, response: Response,
                                 device=Depends(paired_device)):
    response.headers["Cache-Control"] = "private, no-store"
    scope = project_execution_devices.scope_for(project_id, env_id, device)
    return await github_browserstack.claim(db, db[EXECUTIONS], {**scope, "execution_id": execution_id},
                                          device["id"], binding="device_dispatch")


@router.post("/devices/{env_id}/executions/{execution_id}/session", status_code=204)
async def register_device_session(project_id: str, env_id: str, execution_id: RunId, payload: BrowserSession,
                                  device=Depends(paired_device)):
    scope = project_execution_devices.scope_for(project_id, env_id, device)
    await register_worker_session({**scope, "execution_id": execution_id, "execution_token": device["id"]}, payload)


@router.get("/devices/{env_id}/executions/{execution_id}/active", status_code=204)
async def check_device_execution(project_id: str, env_id: str, execution_id: RunId, device=Depends(paired_device)):
    scope = project_execution_devices.scope_for(project_id, env_id, device)
    if not await db[EXECUTIONS].find_one({**scope, "execution_id": execution_id, "execution_token": device["id"],
            "lease_expires_at": {"$gt": utcnow()}, "lifecycle": "running"}, {"_id": 1}):
        raise HTTPException(409, "Execution stopped.")


@router.post("/devices/{env_id}/executions/{execution_id}/finish", status_code=204)
async def finish_device_execution(project_id: str, env_id: str, execution_id: RunId, payload: GithubBrowserReport,
                                  device=Depends(paired_device)):
    scope = project_execution_devices.scope_for(project_id, env_id, device)
    await github_browserstack.finish(db, db[EXECUTIONS], {**scope, "execution_id": execution_id},
                                    device["id"], payload, binding="device_dispatch")


async def snapshot_scope(project_id: str, execution_id: RunId, response: Response,
                         run_id: str | None = Query(None, pattern=r"^[0-9a-f]{32}$"),
                         case_id: str | None = Query(None, pattern=r"^[A-Za-z0-9_-]{1,80}$"),
                         user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    if case_id and not project_automation_available():
        raise HTTPException(404, "Automated case results are unavailable.")
    if case_id and run_id:
        raise HTTPException(422, "Select one result for the snapshots.")
    service = ManualTestSnapshots(db, project_id, execution_id, run_id, case_id)
    await service.check_parent()
    response.headers["Cache-Control"] = "private, no-store"
    return service


@router.get("/executions/{execution_id}/snapshots")
async def list_snapshots(service=Depends(snapshot_scope)):
    return {"snapshots": await service.list(), "max_images": MAX_IMAGES, "max_bytes": MAX_BYTES}


@router.post("/executions/{execution_id}/snapshots", status_code=201)
async def upload_snapshot(request: Request, service=Depends(snapshot_scope)):
    media_type = request.headers.get("content-type")
    if media_type not in IMAGE_FORMATS:
        raise HTTPException(415, "Upload a PNG or JPEG screenshot.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "The screenshot is larger than 2 MB.")
        data.extend(chunk)
    return await service.add(data, media_type)


@router.get("/executions/{execution_id}/snapshots/{snapshot_id}")
async def view_snapshot(snapshot_id: SnapshotId, service=Depends(snapshot_scope)):
    return await service.image(snapshot_id)


@router.get("/attempts/{run_id}/bugs")
async def attempt_bugs(project_id: str, run_id: RunId, response: Response, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    service = AttemptBugs(db)
    return {"draft": await service.preview(project_id, run_id), "links": await service.links(project_id, run_id)}


@router.post("/attempts/{run_id}/bugs", status_code=201)
async def save_attempt_bug(project_id: str, run_id: RunId, payload: BugLinkInput, response: Response, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await AttemptBugs(db).save(project_id, run_id, actor_id(user), payload)


@router.post("/attempts/{run_id}/bug-draft-ai")
async def draft_attempt_bug(project_id: str, run_id: RunId, response: Response, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return await AttemptBugs(db).draft_ai(project_id, run_id, user)
    except AIUsageError as exc:
        raise HTTPException(exc.status_code, exc.public_detail()) from None
    except LLMProviderError:
        raise HTTPException(502, "AI bug drafting was not confirmed. Manual drafting remains available; do not automatically retry.") from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "AI bug drafting was not confirmed. Manual drafting remains available; do not automatically retry.") from None


@router.get("")
async def summaries(project_id: str, response: Response, case_ids: str = Query(max_length=4050), user=Depends(get_current_user)):
    import re
    await require_project_member(project_id, user)
    ids = case_ids.split(",")
    if not 1 <= len(ids) <= 50 or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", item) for item in ids):
        raise HTTPException(422, "Supply up to 50 test case IDs.")
    response.headers["Cache-Control"] = "private, no-store"
    return await TestResults(db).summaries(project_id, ids)


@router.get("/cases/{testcase_id}")
async def history(project_id: str, testcase_id: CaseId, response: Response, skip: int = Query(0, ge=0, le=10000), user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await TestResults(db).history(project_id, testcase_id, skip)


@router.post("/cases/{testcase_id}", status_code=201)
async def record(project_id: str, testcase_id: CaseId, payload: ManualResultInput, response: Response, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await TestResults(db).record_manual(project_id, testcase_id, actor_id(user), payload, actor_name=user.get("name"))


@router.post("/executions", status_code=201)
async def create_execution(project_id: str, payload: ManualExecutionInput, response: Response, user=Depends(get_current_user)):
    await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await TestResults(db).create_execution(project_id, actor_id(user), payload)


@router.get("/executions")
async def executions(project_id: str, response: Response, skip: int = Query(0, ge=0, le=10000), user=Depends(get_current_user)):
    access = await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    result = await TestResults(db).executions(project_id, skip)
    admin = bool(access and access[1].get("role") == "ADMIN")
    for record in result["records"]:
        record["can_clone"] = record["mode"] == "manual" or admin
    return result


@router.post("/executions/{execution_id}/clone", status_code=201)
async def clone_execution(project_id: str, execution_id: RunId, payload: CloneExecutionInput,
                          response: Response, user=Depends(get_current_user)):
    access = await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    results = TestResults(db)
    source = await results.execution_record(project_id, execution_id)
    admin = bool(access and access[1].get("role") == "ADMIN")
    return await results.clone_execution(project_id, source, actor_id(user), payload, can_automate=admin)


@router.get("/automation-environments")
async def automation_environments(project_id: str, response: Response, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await AutomatedExecutions(db).environments(project_id)


@router.post("/executions/automated", status_code=201)
async def create_automated_execution(project_id: str, payload: AutomatedExecutionInput, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    return await AutomatedExecutions(db).create(project_id, actor_id(user), payload)


@router.post("/automation-readiness")
async def automation_readiness(project_id: str, payload: AutomationReadinessInput, response: Response, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    return await AutomatedExecutions(db).readiness(project_id, payload)


@router.post("/executions/{execution_id}/start", status_code=202)
async def start_automated_execution(project_id: str, execution_id: RunId, payload: StartExecutionInput, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    return await AutomatedExecutions(db).control(project_id, execution_id, actor_id(user), expected_digest=payload.manifest_digest)


@router.post("/executions/{execution_id}/cancel")
async def cancel_automated_execution(project_id: str, execution_id: RunId, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    return await AutomatedExecutions(db).control(project_id, execution_id, actor_id(user), cancel=True)


@router.post("/executions/{execution_id}/close-browser", status_code=204)
async def close_local_browser(project_id: str, execution_id: RunId, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    await AutomatedExecutions(db).close_local_browser(project_id, execution_id)


@router.patch("/executions/{execution_id}/mode")
async def change_execution_mode(project_id: str, execution_id: RunId, payload: ExecutionModeInput, user=Depends(get_current_user)):
    await require_project_admin(project_id, user)
    return await AutomatedExecutions(db).change_mode(project_id, execution_id, actor_id(user), payload)


@router.get("/executions/{execution_id}")
async def execution(project_id: str, execution_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")], response: Response, user=Depends(get_current_user)):
    access = await require_project_member(project_id, user)
    response.headers["Cache-Control"] = "private, no-store"
    if project_automation_available():
        await github_browserstack.expire(db[EXECUTIONS], github_browserstack.scope_for(project_id, execution_id))
        await github_browserstack.expire(db[EXECUTIONS], {"project_id": project_id, "execution_id": execution_id,
                                                         "device_dispatch": {"$exists": True}})
    result = await TestResults(db).execution(project_id, execution_id)
    admin = bool(access and access[1].get("role") == "ADMIN")
    result["can_clone"] = result["manifest"].get("mode") == "manual" or admin
    if result["manifest"].get("mode") == "automated":
        result["can_run"] = admin
    if project_automation_available():
        result["can_change_mode"] = admin and not result.pop("mode_locked", False)
    return result
