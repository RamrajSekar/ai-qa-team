from fastapi import APIRouter, BackgroundTasks, Request, Depends, HTTPException
from fastapi.responses import RedirectResponse,JSONResponse
from app.db.connection import db
from app.models.user_model import User, OnboardingModel
from app.config import settings
from app.utils.redis_client import store_refresh_token, get_refresh_token, delete_refresh_token
from passlib.context import CryptContext
from starlette.concurrency import run_in_threadpool
from app.utils.oauth_client import oauth
from app.utils.mongo_helper import serialize_public_user
from app.utils.auth_cookies import clear_auth_cookies, set_access_cookie, set_auth_cookies
import jwt
from app.utils.auth_dependency import get_current_user, role_required, extract_token
from app.utils.jwt_handler import create_access_token, decode_token, create_refresh_token, initial_session_version, session_matches
from datetime import datetime, timezone
from app.models.subscription import Subscription
from app.services.sync_usage import sync_usage
from app.services.project_team_service import activate_pending_memberships
from app.services.platform_role_service import ensure_platform_owner
from app.services.customer_accounts import CustomerAccounts, enabled as accounts_enabled, token_digest
from app.services.auth_email import INVALID_LINK, consume_link, deliver_link, issue_link, limit_delivery_requests
from app.services.invitation_email import require_mail_configuration
from app.utils.safe_validation_route import SafeValidationRoute
from pydantic import BaseModel, EmailStr, Field, SecretStr
from secrets import compare_digest


router = APIRouter(prefix="/auth", tags=["Auth"], route_class=SafeValidationRoute)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class EmailRequest(BaseModel):
    email: EmailStr


class SignupRequest(EmailRequest):
    name: str = Field(min_length=1, max_length=120)
    invitation_token: SecretStr | None = Field(default=None, max_length=256)


class PasswordFromLink(BaseModel):
    token: SecretStr = Field(max_length=108)
    password: SecretStr = Field(min_length=8, max_length=72)


def link_password(body: PasswordFromLink) -> str:
    password = body.password.get_secret_value()
    if len(password.encode("utf-8")) > 72 or "\x00" in password:
        raise HTTPException(422, "Use at least eight characters and at most 72 bytes.")
    return password


async def begin_email_request(request: Request, purpose: str):
    require_mail_configuration()
    await limit_delivery_requests(db, purpose, request.client.host if request.client else "unknown")


def google_identity_metadata(user_info: dict) -> dict:
    """Return the non-secret Google identity fields retained by the application."""
    metadata = {
        "provider": "google",
        "provider_user_id": user_info.get("sub") or user_info.get("id"),
        "email": user_info.get("email"),
        "name": user_info.get("name"),
        "picture": user_info.get("picture"),
        "updated_at": datetime.now(timezone.utc),
    }
    return {key: value for key, value in metadata.items() if value is not None}


def to_json_safe(obj):
    if isinstance(obj, dict):
        return {k: to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_json_safe(v) for v in obj]
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj

@router.post("/signup", status_code=202)
async def signup(body: SignupRequest, request: Request, background_tasks: BackgroundTasks):
    email = str(body.email).strip().lower()
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "A name is required.")
    await begin_email_request(request, "signup")
    if not await db["users"].find_one({"email": email}, {"_id": 1}):
        invitation_id = None
        if accounts_enabled() and body.invitation_token:
            invite = await db["account_invitations"].find_one({"_id": email, "status": "PENDING"})
            if not invite or not compare_digest(invite["token_digest"], token_digest(body.invitation_token.get_secret_value())):
                raise HTTPException(403, "Use a valid account invitation link.")
            invitation_id = invite["invitation_id"]
        token = await issue_link(db, "signup", email, name=name, invitation_id=invitation_id)
        if token:
            background_tasks.add_task(deliver_link, email, "signup", token)
    return {"status": "check_email"}


@router.post("/verify-email")
async def verify_email(body: PasswordFromLink):
    password = link_password(body)
    challenge = await consume_link(db, "signup", body.token.get_secret_value())
    normalized_email = challenge["email"]
    details = challenge["details"]
    try:
        if await db["users"].find_one({"email": normalized_email}, {"_id": 1}):
            raise HTTPException(409, "An account already exists. Sign in or reset your password.")
        hashed_pw = await run_in_threadpool(pwd_context.hash, password)

        # 3️⃣ Create subscription (in memory)
        subscription = Subscription(plan="free")
        subscription.apply_plan_defaults()
        subscription_dict = subscription.model_dump()

        onboarding = OnboardingModel()
        # 4️⃣ Prepare user document (NOT Pydantic model)
        user_doc = {
            "name": details["name"],
            "email": normalized_email,
            "password": hashed_pw,
            "provider": "local",
            "role": "admin",
            "platform_role": "NONE",
            "email_verified_at": datetime.now(timezone.utc),
            "session_version": initial_session_version(),
            "subscription": subscription_dict,
            "onboarding":onboarding.model_dump(),
            "created_at": datetime.now(timezone.utc),
        }

        # 5️⃣ Insert ONLY AFTER everything validated
        if accounts_enabled():
            await CustomerAccounts(db).register(
                user_doc, verified_email=True, expected_invitation_id=details.get("invitation_id"),
            )
        else:
            result = await db["users"].insert_one(user_doc)
            user_doc["_id"] = str(result.inserted_id)
        await ensure_platform_owner(user_doc, trusted_for_bootstrap=True, users_collection=db["users"])

        return {"status": "verified"}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Signup could not be completed. Contact support before retrying a partially created account.") from None


@router.post("/forgot-password", status_code=202)
async def forgot_password(body: EmailRequest, request: Request, background_tasks: BackgroundTasks):
    await begin_email_request(request, "reset")
    email = str(body.email).strip().lower()
    user = await db["users"].find_one({"email": email, "password": {"$type": "string"},
                                     "account_state": {"$ne": "PROVISIONING"}},
                                    {"session_version": 1})
    if user:
        token = await issue_link(db, "reset", email, user_id=user["_id"],
                                 session_version=user.get("session_version"))
        if token:
            background_tasks.add_task(deliver_link, email, "reset", token)
    return {"status": "check_email"}


@router.post("/reset-password")
async def reset_password(body: PasswordFromLink):
    password = link_password(body)
    challenge = await consume_link(db, "reset", body.token.get_secret_value())
    details = challenge["details"]
    version = details["session_version"]
    hashed_pw = await run_in_threadpool(pwd_context.hash, password)
    result = await db["users"].update_one(
        {"_id": details["user_id"], "email": challenge["email"], "password": {"$type": "string"},
         "session_version": version if version is not None else {"$exists": False}},
        {"$set": {"password": hashed_pw}, "$inc": {"session_version": 1}},
    )
    if not result.modified_count:
        raise HTTPException(400, INVALID_LINK)
    response = JSONResponse({"status": "password_updated"})
    clear_auth_cookies(response)
    return response


@router.post("/login")
async def login(credentials: dict):
    if (not isinstance(credentials.get("email"), str) or not credentials["email"].strip()
            or not isinstance(credentials.get("password"), str) or not credentials["password"]
            or len(credentials["email"]) > 320 or len(credentials["password"]) > 4096):
        raise HTTPException(422, "Invalid login fields.")
    user = await db["users"].find_one({"email": str(credentials["email"]).strip().lower()})
    if not user:
        raise HTTPException(401, "Invalid credentials")

    stored_password = user.get("password")
    try:
        valid = isinstance(stored_password, str) and await run_in_threadpool(pwd_context.verify, credentials["password"], stored_password)
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise HTTPException(401, "Invalid credentials")

    if accounts_enabled() or user.get("account_id"):
        await CustomerAccounts(db).require(user)
    await ensure_platform_owner(user, trusted_for_bootstrap=True, users_collection=db["users"])
    user_data = serialize_public_user(user)
    if user.get("account_id"):
        from app.services.account_billing import billing_account
        account = await billing_account(db, user)
        if account:
            user_data["subscription"] = to_json_safe(account["subscription"])
            user_data["billing_scope"] = "ACCOUNT"

    claims = {"email": user_data["email"], "role": user_data["role"], "session_version": user.get("session_version", 0)}
    access = create_access_token(claims)
    refresh = create_refresh_token(claims)

    await run_in_threadpool(store_refresh_token, user_data["email"], refresh)

    # --- FIX: Set cookies ---
    response = JSONResponse({
        "user": user_data,
        "status": "ok"
    })

    set_auth_cookies(response, access, refresh)

    return response

@router.get("/{provider}/login")
async def oauth_login(request: Request, provider: str):
    client = oauth.create_client(provider)
    if client is None:
        raise HTTPException(404, "Unsupported provider")

    redirect_uri = getattr(settings, f"{provider}_redirect_uri", None)
    if not redirect_uri:
        raise HTTPException(500, f"{provider.upper()}_REDIRECT_URI is not configured")
    return await client.authorize_redirect(request, redirect_uri)


@router.get("/{provider}/callback", name="oauth_callback")
async def oauth_callback(request: Request, provider: str):
    """
    OAuth callback:
    - Called by Google/GitHub after user grants access
    - Creates user (if new), issues access + refresh tokens
    - Sets server-side auth cookies and redirects to the frontend dashboard
    """

    try:
        client = oauth.create_client(provider)
        if client is None:
            raise HTTPException(status_code=404, detail="Unsupported provider")

        token = await client.authorize_access_token(request)

        # ---- normalize user info from provider ----
        if provider == "google":
            user_info = token["userinfo"]
        elif provider == "github":
            user_info = await client.get("user", token=token)
            user_info = user_info.json()
        else:
            raise HTTPException(status_code=400, detail="Unsupported provider response")

        if accounts_enabled() and provider == "github":
            email_response = await client.get("user/emails", token=token)
            verified = next((item for item in email_response.json() if item.get("primary") and item.get("verified")), None)
            if not verified:
                raise HTTPException(400, "A verified primary provider email is required.")
            user_info["email"] = verified["email"]
            user_info["email_verified"] = True
        if accounts_enabled() and user_info.get("email_verified") is not True:
            raise HTTPException(400, "A verified provider email is required.")
        email = str(user_info.get("email") or "").strip().lower()
        name = user_info.get("name") or user_info.get("login")

        if not email:
            raise HTTPException(status_code=400, detail="Email not provided by provider")

        # ---- UPSERT USER ----
        existing = await db["users"].find_one({"email": email})
        if provider == "google":
            integration_data = google_identity_metadata(user_info)
        else:
            # Repository-provider credentials remain outside this Google-only
            # remediation and are still required by the legacy import flow.
            integration_data = {
                "access_token": token.get("access_token"),
                "token_type": token.get("token_type"),
                "scope": token.get("scope"),
                "raw": token,
            }

        if not existing:
            # brand new user
            new_user = User(
                _id=str(user_info["id"]) if user_info.get("id") is not None else None,
                name=name,
                email=email,
                provider=provider,
                role="tester",
            )

            user_doc = new_user.model_dump(by_alias=True, exclude_none=True)

            # 🔥 ADD SUBSCRIPTION + LIMITS
            subscription = Subscription(plan="free")
            subscription.apply_plan_defaults()
            user_doc["subscription"] = subscription.model_dump()

            # 🔥 ADD ONBOARDING STRUCTURE
            user_doc["onboarding"] = OnboardingModel().model_dump()

            # 🔥 ADD REQUIRED METADATA
            user_doc["created_at"] = datetime.utcnow()
            user_doc["session_version"] = initial_session_version()

            user_doc["integrations"] = {provider: integration_data}

            if accounts_enabled():
                await CustomerAccounts(db).register(user_doc, verified_email=True)
            else:
                await db["users"].insert_one(user_doc)
            persisted_role = user_doc["role"]

        else:
            if accounts_enabled() or existing.get("account_id"):
                if user_info.get("email_verified") is not True:
                    raise HTTPException(400, "A verified provider email is required.")
                await CustomerAccounts(db).require(existing)
            # existing user → update integrations
            await db["users"].update_one(
                {"email": email},
                {
                    "$set": {
                        "provider": provider,
                        # Replacing the complete Google integration object also
                        # removes legacy raw/access/refresh/ID token fields.
                        f"integrations.{provider}": integration_data,
                        # 🔥 Ensure subscription exists (self-heal)
                        "subscription": existing.get("subscription") or Subscription(plan="free").model_dump(),
                        "onboarding": existing.get("onboarding") or OnboardingModel().model_dump(),
                    }
                }
            )
            persisted_role = existing.get("role", "tester")

        persisted_user = await db["users"].find_one({"email": email})
        if persisted_user:
            await ensure_platform_owner(
                persisted_user,
                trusted_for_bootstrap=provider == "google" and user_info.get("email_verified") is True,
                users_collection=db["users"],
            )
        if persisted_user and provider == "google" and user_info.get("email_verified") is True:
            await activate_pending_memberships(persisted_user)

        # ---- issue tokens using the persisted application role ----
        claims = {"email": email, "role": persisted_role, "session_version": (persisted_user or {}).get("session_version", 0)}
        access_token = create_access_token(claims)
        refresh_token = create_refresh_token(claims)

        # store refresh token in Redis
        await run_in_threadpool(store_refresh_token, email, refresh_token)

        if not settings.frontend_url:
            raise HTTPException(status_code=500, detail="FRONTEND_URL is not configured")
        frontend_base = settings.frontend_url.rstrip("/")
        redirect_url = f"{frontend_base}/dashboard"
        response = RedirectResponse(url=redirect_url)
        set_auth_cookies(response, access_token, refresh_token)

        return response

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=503, detail="OAuth sign-in could not be completed.") from None

@router.post("/refresh")
async def refresh_token(request: Request):
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=400, detail="Missing refresh token")

    try:
        payload = decode_token(refresh_token, expected_type="refresh")
        email = payload.get("email")
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    stored = await run_in_threadpool(get_refresh_token, email)
    if stored != refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token expired or revoked")

    user = await db["users"].find_one({"email": email})
    if not user or not session_matches(payload, user):
        raise HTTPException(401, "Refresh token expired or revoked")
    if accounts_enabled() or user.get("account_id"):
        await CustomerAccounts(db).require(user)
    # Issue NEW access token
    new_access = create_access_token({"email": email, "role": payload.get("role"), "session_version": user.get("session_version", 0)})
    response = JSONResponse({"status": "ok"})
    set_access_cookie(response, new_access)

    return response


@router.patch("/update-role")
async def update_user_role(
    data: dict,
    current_user=Depends(role_required("admin"))
):
    """
    Allows only Admins to promote or demote users.
    Expects JSON like:
    {
      "email": "tester@example.com",
      "new_role": "lead"
    }
    """
    email = data.get("email")
    new_role = data.get("new_role")

    if not email or not new_role:
        raise HTTPException(status_code=400, detail="Email and new_role are required")

    if new_role not in ["tester", "lead", "admin"]:
        raise HTTPException(status_code=400, detail="Invalid role value")

    account_scope = {}
    if accounts_enabled() or current_user.get("account_id"):
        account = await CustomerAccounts(db).admin(current_user)
        account_scope["account_id"] = account["_id"]
    # Update the role in MongoDB
    result = await db["users"].update_one(
        {"email": email, **account_scope},
        {"$set": {"role": new_role}}
    )

    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="User not found or role unchanged")

    return {
        "message": f"User {email} promoted to {new_role}",
        "updated_by": current_user["email"]
    }

@router.get("/me")
async def get_my_profile(request: Request, refresh_usage: bool = True):
    token = extract_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        payload = decode_token(token)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Access token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid access token")

    user_email = payload.get("email")
    if not user_email:
        raise HTTPException(status_code=400, detail="Invalid token payload")

    user = await db["users"].find_one({"email": user_email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not session_matches(payload, user):
        raise HTTPException(401, "Session expired or revoked")

    if accounts_enabled() or user.get("account_id"):
        await CustomerAccounts(db).require(user)
    if refresh_usage:
        await sync_usage(user_email)
        user = await db["users"].find_one({"email": user_email})
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

    await ensure_platform_owner(
        user,
        trusted_for_bootstrap=user.get("provider", "local") == "local",
        users_collection=db["users"],
    )
    user_data = serialize_public_user(user)

    user_data["token_issued_to"] = user_email
    if user.get("account_id"):
        from app.services.account_billing import billing_account
        account = await billing_account(db, user)
        if account:
            user_data["subscription"] = to_json_safe(account["subscription"])
            user_data["billing_scope"] = "ACCOUNT"
    user_data["token_checked_at"] = datetime.utcnow().isoformat()

    return {"ok": True, "user": user_data}


# @router.post("/logout")
# async def logout(current_user=Depends(get_current_user)):
#     delete_refresh_token(current_user["email"])
    return {"message": "Logged out successfully"}

@router.post("/logout")
async def logout(current_user=Depends(get_current_user)):
    # 1️⃣ Invalidate refresh token in Redis
    await run_in_threadpool(delete_refresh_token, current_user["email"])

    # 2️⃣ Build response
    response = JSONResponse({"message": "Logged out successfully"})

    # 3️⃣ Clear cookies with the same shared attributes used when setting them
    clear_auth_cookies(response)

    return response
