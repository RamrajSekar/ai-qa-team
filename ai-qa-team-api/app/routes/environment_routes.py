from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field, SecretStr
from typing import Optional
from app.utils.safe_validation_route import SafeValidationRoute

from app.utils.auth_dependency import get_current_user
from app.db.connection import db
from app.models.approved_visual_run import Contract
from app.services import browserstack_connections, project_execution_devices
from app.models.environment_model import (
    ProjectEnvironment,
    ProjectEnvironmentResponse,
)
from app.services.project_environment_service import (
    create_environment,
    list_environments,
    get_environment,
    update_environment,
    delete_environment,
)



router = APIRouter(prefix="/environments", tags=["Environments"], route_class=SafeValidationRoute)


class BrowserStackCredentials(Contract):
    username: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_.@+-]+$")
    access_key: SecretStr = Field(min_length=1, max_length=200)


@router.get("/execution-settings/{project_id}/browserstack")
async def browserstack_status(project_id: str, user=Depends(get_current_user)):
    return await browserstack_connections.connection_status(db, project_id, user)


@router.put("/execution-settings/{project_id}/browserstack", status_code=204)
async def connect_browserstack(project_id: str, payload: BrowserStackCredentials, user=Depends(get_current_user)):
    await browserstack_connections.save_connection(db, project_id, user, payload)


@router.delete("/execution-settings/{project_id}/browserstack", status_code=204)
async def disconnect_browserstack(project_id: str, user=Depends(get_current_user)):
    await browserstack_connections.save_connection(db, project_id, user, None)


@router.get("/execution-settings/{project_id}/{env_id}/device")
async def device_status(project_id: str, env_id: str, user=Depends(get_current_user)):
    return await project_execution_devices.configure(db, project_id, env_id, user, action="status")


@router.post("/execution-settings/{project_id}/{env_id}/device")
async def pair_device(project_id: str, env_id: str, response: Response, user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return await project_execution_devices.configure(db, project_id, env_id, user, action="pair")


@router.delete("/execution-settings/{project_id}/{env_id}/device")
async def revoke_device(project_id: str, env_id: str, user=Depends(get_current_user)):
    return await project_execution_devices.configure(db, project_id, env_id, user, action="revoke")

# -------------------------------------------------------
# CREATE ENVIRONMENT
# -------------------------------------------------------
@router.post(
    "",
    response_model=ProjectEnvironmentResponse,
    summary="Create Environment",
    description="Create a new environment for a project",
)
async def create_env(
    env: ProjectEnvironment,
    current_user=Depends(get_current_user)
):
    return await create_environment(env, current_user)

# -------------------------------------------------------
# LIST ENVIRONMENTS
# -------------------------------------------------------
@router.get(
    "",
    response_model=list[ProjectEnvironmentResponse],
    summary="List Environments",
)
@router.get(
    "/",
    response_model=list[ProjectEnvironmentResponse],
    summary="List Environments",
)
async def get_envs(
    project_id: Optional[str] = Query(None),
    current_user=Depends(get_current_user)
):
    return await list_environments(project_id, current_user)

# -------------------------------------------------------
# GET SINGLE ENVIRONMENT
# -------------------------------------------------------
@router.get(
    "/{env_id}",
    response_model=ProjectEnvironmentResponse,
    summary="Get Environment by ID",
)
async def get_env(
    env_id: str,
    current_user=Depends(get_current_user)
):
    return await get_environment(env_id, current_user)

# -------------------------------------------------------
# UPDATE ENVIRONMENT
# -------------------------------------------------------
@router.patch(
    "/{env_id}",
    response_model=ProjectEnvironmentResponse,
    summary="Update Environment",
)
async def patch_env(
    env_id: str,
    env: ProjectEnvironment,
    current_user=Depends(get_current_user)
):
    return await update_environment(env_id, env, current_user)

# -------------------------------------------------------
# DELETE ENVIRONMENT
# -------------------------------------------------------
@router.delete(
    "/{env_id}",
    summary="Delete Environment",
)
async def delete_env(
    env_id: str,
    current_user=Depends(get_current_user)
):
    return await delete_environment(env_id, current_user)
