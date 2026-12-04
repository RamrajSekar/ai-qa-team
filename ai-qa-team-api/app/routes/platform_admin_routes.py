from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from app.models.prompt_registry_model import PromptDraftCreate, PromptDraftUpdate
from app.db.connection import db
from app.config import settings
from app.services.customer_deletion import erase_customer, review_customer_deletion
from app.services.customer_deletion_fence import maintenance_status
from app.services.platform_customers import list_customers, set_customer_access
from app.services.platform_managed_ai import recent_managed_ai_runs
from app.services.platform_revenue import RevenueMode, revenue_summary
from app.services.prompt_registry_service import activate_version, create_draft, get_prompt_definition, list_prompts, list_versions, update_draft
from app.utils.safe_validation_route import SafeValidationRoute
from app.utils.platform_authorization import require_platform_admin, require_platform_owner

router = APIRouter(prefix="/platform-admin", tags=["Platform Administration"], route_class=SafeValidationRoute)


class CustomerDeletionConfirmation(BaseModel):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def require_customer_deletion():
    if not settings.features.platform_customer_deletion:
        raise HTTPException(404, "Permanent customer deletion is unavailable.")


@router.get("")
async def platform_admin_dashboard(current_user=Depends(require_platform_admin)):
    return {"available_modules": ["CUSTOMERS", "PROMPT_MANAGEMENT"]}


@router.get("/revenue")
async def get_revenue(response: Response, mode: RevenueMode = "live", current_user=Depends(require_platform_owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await revenue_summary(db, mode)


@router.get("/customers")
async def get_customers(
    response: Response,
    after: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=25, ge=1, le=50),
    plan: Literal["free", "paid"] | None = None,
    current_user=Depends(require_platform_admin),
):
    response.headers["Cache-Control"] = "private, no-store"
    page = await list_customers(db, after=after, limit=limit, plan=plan)
    if settings.features.platform_customer_deletion and current_user.get("platform_role") == "OWNER":
        page["deletion_ready"] = (await maintenance_status(db))["mode"] == "paused"
    return page


@router.get("/customers/{account_id}/managed-ai")
async def get_customer_managed_ai(
    response: Response,
    account_id: str = Path(pattern=r"^ACC_[0-9a-f]{32}$"),
    current_user=Depends(require_platform_owner),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await recent_managed_ai_runs(db, account_id)


@router.patch("/customers/{account_id}/access/{action}")
async def change_customer_access(
    account_id: str,
    action: Literal["revoke", "restore"],
    current_user=Depends(require_platform_owner),
):
    return await set_customer_access(db, account_id, actor=current_user, revoke=action == "revoke")


@router.get("/customers/{account_id}/deletion", dependencies=[Depends(require_customer_deletion)])
async def get_customer_deletion(account_id: str, response: Response, current_user=Depends(require_platform_owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await review_customer_deletion(db, account_id, current_user)


@router.delete("/customers/{account_id}/deletion", dependencies=[Depends(require_customer_deletion)])
async def delete_customer(account_id: str, body: CustomerDeletionConfirmation, response: Response,
                          current_user=Depends(require_platform_owner)):
    response.headers["Cache-Control"] = "private, no-store"
    return await erase_customer(db, account_id, current_user, body.digest)


@router.get("/prompts")
async def get_prompts(current_user=Depends(require_platform_admin)):
    return await list_prompts()


@router.get("/prompts/{prompt_key}")
async def get_prompt(prompt_key: str, current_user=Depends(require_platform_admin)):
    return await get_prompt_definition(prompt_key)


@router.get("/prompts/{prompt_key}/versions")
async def get_prompt_versions(prompt_key: str, current_user=Depends(require_platform_admin)):
    return await list_versions(prompt_key)


@router.post("/prompts/{prompt_key}/versions")
async def post_prompt_version(prompt_key: str, payload: PromptDraftCreate, current_user=Depends(require_platform_admin)):
    return await create_draft(prompt_key, current_user["email"], payload.base_version)


@router.patch("/prompts/{prompt_key}/versions/{version}")
async def patch_prompt_version(prompt_key: str, version: int, payload: PromptDraftUpdate, current_user=Depends(require_platform_admin)):
    return await update_draft(prompt_key, version, payload.system_prompt)


@router.post("/prompts/{prompt_key}/versions/{version}/activate")
async def post_activate_prompt_version(prompt_key: str, version: int, current_user=Depends(require_platform_admin)):
    return await activate_version(prompt_key, version)
