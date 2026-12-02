from typing import Literal

from fastapi import APIRouter, Depends, Query, Response

from app.models.prompt_registry_model import PromptDraftCreate, PromptDraftUpdate
from app.db.connection import db
from app.services.platform_customers import list_customers, set_customer_access
from app.services.prompt_registry_service import activate_version, create_draft, get_prompt_definition, list_prompts, list_versions, update_draft
from app.utils.safe_validation_route import SafeValidationRoute
from app.utils.platform_authorization import require_platform_admin, require_platform_owner

router = APIRouter(prefix="/platform-admin", tags=["Platform Administration"], route_class=SafeValidationRoute)


@router.get("")
async def platform_admin_dashboard(current_user=Depends(require_platform_admin)):
    return {"available_modules": ["CUSTOMERS", "PROMPT_MANAGEMENT"]}


@router.get("/customers")
async def get_customers(
    response: Response,
    after: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=25, ge=1, le=50),
    plan: Literal["free", "paid"] | None = None,
    current_user=Depends(require_platform_admin),
):
    response.headers["Cache-Control"] = "private, no-store"
    return await list_customers(db, after=after, limit=limit, plan=plan)


@router.patch("/customers/{account_id}/access/{action}")
async def change_customer_access(
    account_id: str,
    action: Literal["revoke", "restore"],
    current_user=Depends(require_platform_owner),
):
    return await set_customer_access(db, account_id, actor=current_user, revoke=action == "revoke")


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
