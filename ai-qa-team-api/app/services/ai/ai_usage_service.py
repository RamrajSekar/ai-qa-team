from app.services.customer_accounts import CustomerAccounts, enabled as accounts_enabled
from app.services.account_billing import billing_account
import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

from pymongo import ReturnDocument

from app.config import settings
from app.db.connection import db
from app.services.ai.ai_usage_policy import AIOperation, AIUsageError, AIUsagePolicy, get_ai_usage_policy
from app.services.ai.base_provider import LLMProviderError, LLMRequest, LLMResponse
from app.services.ai.llm_gateway import LLMGateway, ResolvedLLMContext
from app.utils import redis_client as redis_module


logger = logging.getLogger(__name__)


def _month_period(now: datetime) -> tuple[datetime, datetime]:
    start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    end = datetime(now.year + (now.month == 12), 1 if now.month == 12 else now.month + 1, 1, tzinfo=timezone.utc)
    return start, end


def _identity(user: dict) -> tuple[str, str]:
    email = str(user.get("email") or "").strip().lower()
    user_id = str(user.get("_id") or user.get("id") or email)
    return email, user_id


class AIUsageService:
    """Server-owned policy, reservation, limiting, invocation, and telemetry boundary."""

    def __init__(self, *, database=None, redis_backend=None, gateway=None, now=None):
        self.db = database if database is not None else db
        self.redis = redis_backend if redis_backend is not None else redis_module.redis_client
        self.gateway = gateway or LLMGateway()
        self.now = now or (lambda: datetime.now(timezone.utc))

    async def execute(self, operation: AIOperation | str, project_id: str, user: dict, request: LLMRequest) -> LLMResponse:
        policy = get_ai_usage_policy(operation)
        if len(request.prompt) > policy.max_input_chars:
            raise AIUsageError("AI_INPUT_TOO_LARGE", 413, "The AI input exceeds the allowed size.")

        project, email, user_id = await self._authorize(project_id, user)
        billing_owner = str(project.get("created_by") or "").strip().lower()
        account = await billing_account(self.db, user)
        if account:
            billing_owner = account["_id"]
        try:
            context = await self.gateway.resolve(project_id, request)
        except LLMProviderError as exc:
            raise AIUsageError(exc.code, 400, str(exc)) from None
        except Exception:
            raise AIUsageError("AI_CONFIGURATION_ERROR", 503, "AI is not configured for this project.") from None
        bounded_request = replace(
            request, model=context.model,
            max_tokens=min(request.max_tokens or policy.max_output_tokens, policy.max_output_tokens),
        )
        await self._take_rate_limit(policy, project_id, user_id)
        concurrency_key = await self._take_concurrency(policy, project_id, user_id)

        reservation = None
        spend_record = None
        spend = None
        usage_id = f"AIU-{uuid4().hex}"
        started_at = self.now()
        try:
            from app.services.ai.managed_spend import guard_active
            guarded = context.mode == "MANAGED" and (await guard_active(self.db)
                or bool((account or {}).get("billing", {}).get("managed_spend_required")))
            if guarded:
                if context.provider_id != "openai":
                    raise AIUsageError("MANAGED_MODEL_UNSUPPORTED", 503, "Managed AI cost policy does not support this provider.")
                from app.services.ai.managed_spend import ManagedSpend
                spend = ManagedSpend(self.db)
                owner = account["subscription"] if account else (await self.db["users"].find_one({"email": billing_owner}))["subscription"]
                resolved_model = context.model or getattr(context.provider, "default_model", None)
                spend_record = await spend.reserve(usage_id, billing_owner, owner.get("plan", "free"), resolved_model,
                    bounded_request.max_tokens, now=started_at)
                context = replace(context, model=spend_record["model"])
                bounded_request = replace(bounded_request, model=spend_record["model"],
                    max_tokens=spend_record["output_bound"], max_retries=0, spend_reservation_id=usage_id)
            reservation = await self._reserve(billing_owner, policy, started_at, mode=context.mode)
            record = self._record(usage_id, project_id, user_id, email, billing_owner, policy, context, request, started_at, reservation)
            await self.db["ai_usage_records"].insert_one(record)
            if spend_record:
                await spend.submitted(spend_record)
            try:
                response = await self.gateway.generate_resolved(context, bounded_request)
            except Exception as exc:
                if spend_record:
                    if isinstance(exc, LLMProviderError) and exc.status_code in (400, 401, 403, 404, 422, 429):
                        await spend.settle(spend_record, rejected=True)
                    else:
                        await spend.unknown(spend_record)
                consume = self._consume_failed_attempt(exc)
                if not consume:
                    await self._release_reservation(billing_owner, policy, reservation)
                await self._finish_failed(usage_id, exc, reservation["units"] if consume else 0)
                self._log_provider_failure(policy, project_id, context, bounded_request, usage_id, exc)
                if isinstance(exc, LLMProviderError):
                    raise
                raise AIUsageError("AI_PROVIDER_FAILED", 502, "The AI provider could not complete the request.") from None
            if spend_record:
                await spend.settle(spend_record, input_tokens=response.input_tokens, output_tokens=response.output_tokens,
                    response_model=response.model)
            await self.db["ai_usage_records"].update_one(
                {"usage_id": usage_id},
                {"$set": {
                    "status": "SUCCEEDED", "credits_consumed": reservation["units"], "units_consumed": reservation["units"],
                    "provider_id": response.provider_id, "model": response.model,
                    "input_tokens": response.input_tokens, "output_tokens": response.output_tokens,
                    "total_tokens": response.total_tokens, "completed_at": self.now(),
                }},
            )
            logger.info(
                "AI operation completed operation=%s project=%s provider=%s model=%s status=SUCCEEDED tokens=%s",
                policy.operation.value, project_id, response.provider_id, response.model, response.total_tokens,
            )
            return response
        except Exception:
            if reservation is not None and not await self.db["ai_usage_records"].find_one({"usage_id": usage_id}):
                await self._release_reservation(billing_owner, policy, reservation)
            raise
        finally:
            if spend_record:
                # A confirmed pre-submission failure is releasable. Submitted/unknown
                # work retains capacity across process restarts, outages and periods.
                try:
                    await spend.settle(spend_record, release_unsubmitted=True)
                except Exception:
                    logger.warning("Managed spend reservation requires reconciliation usage_id=%s", usage_id)
            await self._release_concurrency(concurrency_key)

    async def _authorize(self, project_id: str, user: dict) -> tuple[dict, str, str]:
        email, user_id = _identity(user)
        project = await self.db["projects"].find_one({"project_id": project_id})
        if not project or not email:
            raise AIUsageError("AI_ACCESS_DENIED", 404, "Project not found or access denied.")
        if accounts_enabled() or user.get("account_id") or project.get("account_id"):
            try:
                await CustomerAccounts(self.db).project(project, user)
            except Exception:
                raise AIUsageError("AI_ACCESS_DENIED", 404, "Project not found or access denied.") from None
        owner = str(project.get("created_by") or "").strip().lower()
        if owner != email:
            membership = await self.db["project_memberships"].find_one({
                "project_id": project_id, "email": email, "status": "ACTIVE",
            })
            if not membership:
                raise AIUsageError("AI_ACCESS_DENIED", 404, "Project not found or access denied.")
        return project, email, user_id

    async def _reserve(self, billing_owner: str, policy: AIUsagePolicy, now: datetime, *, mode="MANAGED") -> dict:
        if mode not in {"MANAGED", "BYOK"}:
            raise AIUsageError("AI_MODE_UNSUPPORTED", 400, "Unsupported AI billing mode.")
        start, end = _month_period(now)
        start_value, end_value = start.isoformat(), end.isoformat()
        account_mode = billing_owner.startswith("ACC_") and "@" not in billing_owner
        collection = self.db["customer_accounts" if account_mode else "users"]
        identity = {"_id": billing_owner, "billing_version": 1, "status": "ACTIVE"} if account_mode else {"email": billing_owner}
        owner = await collection.find_one(identity)
        if not owner or owner.get("subscription", {}).get("status") != "active":
            raise AIUsageError("AI_USAGE_LIMIT_EXCEEDED", 403, "No active AI allowance is available.")
        if account_mode:
            from app.services.billing.access import consumption_allowed
            if not consumption_allowed(owner, now=now):
                raise AIUsageError("BILLING_ATTENTION_REQUIRED", 403, "Billing needs attention. Manual work stays available.")
        separate = account_mode and owner.get("subscription", {}).get("ai_allowance_version") == 1
        if settings.features.separate_ai_allowances and not separate:
            raise AIUsageError("AI_ALLOWANCE_MIGRATION_REQUIRED", 409, "Separate AI allowance migration is required.")
        usage_field = "managed_ai_credits_used" if mode == "MANAGED" else "byok_ai_requests_used"
        limit_field = "managed_ai_credits_limit" if mode == "MANAGED" else "byok_ai_requests_limit"
        if not separate:
            usage_field, limit_field = "ai_gen_used", "ai_gen_limit"
        units = 1 if separate and mode == "BYOK" else policy.credit_cost
        reset = {"subscription.usage.ai_gen_used": 0, "subscription.ai_usage_period_start": start_value,
                 "subscription.ai_usage_period_end": end_value}
        if separate:
            reset.update({"subscription.usage.managed_ai_credits_used": 0, "subscription.usage.byok_ai_requests_used": 0})
        rollover = {"$or": [{"subscription.ai_usage_period_start": {"$lt": start_value}}, {"subscription.ai_usage_period_start": None}]} if separate else {"subscription.ai_usage_period_start": {"$ne": start_value}}
        await collection.update_one({**identity, **rollover}, {"$set": reset})
        owner = await collection.find_one(identity)
        if not owner or owner.get("subscription", {}).get("status") != "active":
            raise AIUsageError("AI_USAGE_LIMIT_EXCEEDED", 403, "No active AI allowance is available.")
        if account_mode:
            from app.services.billing.access import consumption_allowed
            if not consumption_allowed(owner, now=now):
                raise AIUsageError("BILLING_ATTENTION_REQUIRED", 403, "Billing needs attention. Manual work stays available.")
        allowance = owner.get("subscription", {}).get("limits", {}).get(limit_field)
        if separate and (not isinstance(allowance, int) or isinstance(allowance, bool) or allowance < 0):
            raise AIUsageError("AI_ALLOWANCE_NOT_CONFIGURED", 503, "The AI allowance is not configured.")
        query = {**identity, "subscription.status": "active", "subscription.ai_usage_period_start": start_value}
        if account_mode and owner.get("billing", {}).get("managed_spend_required"):
            query["billing"] = owner["billing"]
        if separate:
            query["subscription.ai_allowance_version"] = 1
            query["subscription.limits." + limit_field] = allowance
        if allowance is not None:
            query["subscription.usage." + usage_field] = {"$lte": max(allowance - units, -1)}
        increments = {"subscription.usage." + usage_field: units}
        if separate:
            increments["subscription.usage.ai_gen_used"] = units  # Legacy aggregate for compatibility, not a third pool.
        updated = await collection.find_one_and_update(query, {"$inc": increments}, return_document=ReturnDocument.AFTER)
        if not updated:
            raise AIUsageError("AI_USAGE_LIMIT_EXCEEDED", 403, "The " + ("BYOK request" if mode == "BYOK" else "Managed AI credit") + " allowance has been reached.")
        return {"period_start": start_value, "period_end": end_value, "allowance": allowance,
                "usage_field": usage_field, "units": units, "mode": mode, "separate": separate}

    async def _release_reservation(self, billing_owner: str, policy: AIUsagePolicy, reservation: dict) -> None:
        account_mode = billing_owner.startswith("ACC_") and "@" not in billing_owner
        field = "subscription.usage." + reservation["usage_field"]
        units = reservation["units"]
        changes = {field: -units}
        if reservation["separate"]:
            changes["subscription.usage.ai_gen_used"] = -units
        await self.db["customer_accounts" if account_mode else "users"].update_one(
            {**({"_id": billing_owner} if account_mode else {"email": billing_owner}), "subscription.ai_usage_period_start": reservation["period_start"], field: {"$gte": units}},
            {"$inc": changes})

    def _record(self, usage_id: str, project_id: str, user_id: str, email: str, billing_owner: str,
                policy: AIUsagePolicy, context: ResolvedLLMContext, request: LLMRequest,
                started_at: datetime, reservation: dict) -> dict:
        return {
            "usage_id": usage_id, "project_id": project_id, "user_id": user_id, "user_email": email,
            **({"story_id": request.story_id} if context.mode == "MANAGED" and request.story_id else {}),
            **({"scenario_id": request.scenario_id} if context.mode == "MANAGED" and request.scenario_id else {}),
            "billing_owner": billing_owner, "operation_type": policy.operation.value, "ai_mode": context.mode,
            **({"account_id": billing_owner, "billing_scope": "ACCOUNT"} if billing_owner.startswith("ACC_") and "@" not in billing_owner else {"billing_scope": "USER"}),
            "provider_id": context.provider_id, "model": context.model, "credits_reserved": reservation["units"],
            "units_reserved": reservation["units"], "units_consumed": 0,
            "usage_unit": ("BYOK_AI_REQUEST" if context.mode == "BYOK" else "MANAGED_AI_CREDIT") if reservation["separate"] else "LEGACY_AI_CREDIT",
            "credits_consumed": 0, "input_units": len(request.prompt), "input_unit_type": "CHARACTERS",
            "prompt_key": request.prompt_key, "prompt_version": request.prompt_version,
            "input_tokens": None, "output_tokens": None, "total_tokens": None, "status": "STARTED",
            "started_at": started_at, "completed_at": None, "billing_period_start": reservation["period_start"],
            "billing_period_end": reservation["period_end"], "estimated_managed_cost": None,
            "cost_currency": None, "managed_cost_eligible": context.mode == "MANAGED",
        }

    async def _finish_failed(self, usage_id: str, exc: Exception, credits_consumed: int) -> None:
        code = exc.code if isinstance(exc, LLMProviderError) else "AI_PROVIDER_FAILED"
        await self.db["ai_usage_records"].update_one(
            {"usage_id": usage_id},
            {"$set": {"status": "FAILED", "error_code": code, "credits_consumed": credits_consumed, "units_consumed": credits_consumed, "completed_at": self.now()}},
        )

    @staticmethod
    def _log_provider_failure(policy: AIUsagePolicy, project_id: str, context: ResolvedLLMContext,
                              request: LLMRequest, usage_id: str, exc: Exception) -> None:
        provider_error = exc if isinstance(exc, LLMProviderError) else None
        logger.warning(
            "AI operation failed operation=%s project=%s provider=%s model=%s status=FAILED "
            "error_code=%s provider_status=%s provider_error_type=%s provider_error_code=%s "
            "provider_error_param=%s provider_request_id=%s structured_output=%s schema_name=%s usage_id=%s",
            policy.operation.value, project_id, context.provider_id, context.model,
            provider_error.code if provider_error else "AI_PROVIDER_FAILED",
            provider_error.status_code if provider_error else None,
            provider_error.provider_error_type if provider_error else None,
            provider_error.provider_error_code if provider_error else None,
            provider_error.provider_error_param if provider_error else None,
            provider_error.provider_request_id if provider_error else None,
            request.response_schema is not None, request.response_schema_name, usage_id,
        )

    @staticmethod
    def _consume_failed_attempt(exc: Exception) -> bool:
        if isinstance(exc, LLMProviderError):
            return exc.code in {"TIMEOUT", "PROVIDER_UNAVAILABLE"}
        return True

    async def _take_rate_limit(self, policy: AIUsagePolicy, project_id: str, user_id: str) -> None:
        key = f"ai:rate:{project_id}:{user_id}:{policy.operation.value}"
        self._require_distributed_limiter()
        try:
            count = await asyncio.to_thread(self.redis.incr, key)
            if count == 1:
                await asyncio.to_thread(self.redis.expire, key, policy.rate_limit_window_seconds)
        except Exception:
            raise AIUsageError("AI_LIMITER_UNAVAILABLE", 503, "AI request controls are temporarily unavailable.") from None
        if count > policy.rate_limit_requests:
            raise AIUsageError("AI_RATE_LIMITED", 429, "Too many AI requests. Try again later.")

    async def _take_concurrency(self, policy: AIUsagePolicy, project_id: str, user_id: str) -> str:
        key = f"ai:concurrency:{project_id}:{user_id}:{policy.operation.value}"
        self._require_distributed_limiter()
        try:
            count = await asyncio.to_thread(self.redis.incr, key)
            if count == 1:
                await asyncio.to_thread(self.redis.expire, key, policy.concurrency_ttl_seconds)
        except Exception:
            raise AIUsageError("AI_LIMITER_UNAVAILABLE", 503, "AI request controls are temporarily unavailable.") from None
        if count > policy.max_concurrent_requests:
            try:
                await asyncio.to_thread(self.redis.decr, key)
            except Exception:
                logger.warning("AI rejected concurrency increment could not be released")
            raise AIUsageError("AI_CONCURRENCY_LIMIT", 429, "Another AI operation is already running.")
        return key

    def _require_distributed_limiter(self) -> None:
        if settings.app_env.lower() == "production" and isinstance(self.redis, redis_module.LocalCache):
            raise AIUsageError("AI_LIMITER_UNAVAILABLE", 503, "AI request controls are temporarily unavailable.")

    async def _release_concurrency(self, key: str) -> None:
        try:
            remaining = await asyncio.to_thread(self.redis.decr, key)
            if remaining <= 0:
                await asyncio.to_thread(self.redis.delete, key)
        except Exception:
            # The bounded TTL releases abandoned slots even if Redis fails here.
            logger.warning("AI concurrency slot release failed")
