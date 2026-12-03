import base64
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import HTTPException
from openai import AsyncOpenAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TEST_ENV = {"MONGO_URI": "mongodb://localhost:27017", "MONGO_DB": "ai_tests", "REDIS_HOST": "localhost", "REDIS_PORT": "6379",
    "REDIS_USERNAME": "test", "REDIS_PASSWORD": "test", "SESSION_SECRET_KEY": "test", "JWT_SECRET_KEY": "test", "OPENAI_API_KEY": ""}

with patch.dict(os.environ, TEST_ENV):
    from app.models.ai_configuration_model import AIConfigurationInput
    from app.routes import ai_configuration_routes
    from app.services.ai import ai_configuration_service
    from app.services.ai.base_provider import LLMProviderError, LLMRequest, strict_json_schema
    from app.services.ai.llm_gateway import LLMGateway
    from app.services.ai.openai_provider import OpenAIProvider
    from app.services.ai.azure_openai_provider import AzureOpenAIProvider
    from app.services.ai.provider_errors import normalize_provider_error
    from app.services.ai.provider_registry import ProviderRegistry
    from app.services.secrets import encrypted_mongo
    from app.services.secrets.encrypted_mongo import EncryptedMongoSecretStore
    from app.models.test_intent_model import TestIntentV1


class Result:
    def __init__(self, deleted_count=0): self.deleted_count = deleted_count


class Collection:
    def __init__(self): self.documents = []
    async def find_one(self, query): return next((d for d in self.documents if all(d.get(k) == v for k, v in query.items())), None)
    async def insert_one(self, document): self.documents.append(document.copy())
    async def update_one(self, query, update, upsert=False):
        item = await self.find_one(query)
        if item: item.update(update.get("$set", {}))
        elif upsert: self.documents.append({**query, **update.get("$set", {})})
    async def delete_one(self, query):
        item = await self.find_one(query)
        if item: self.documents.remove(item); return Result(1)
        return Result()


class DB(dict):
    def __missing__(self, key): self[key] = Collection(); return self[key]


class Provider:
    def __init__(self, fail=False): self.fail = fail
    async def validate_connection(self, model=None):
        if self.fail: raise LLMProviderError("AUTHENTICATION_ERROR", "The provider connection could not be validated.")
    async def generate(self, request): return type("Response", (), {"text": "ok", "provider_id": "openai"})()


class AIConfigurationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = DB(); self.key = base64.urlsafe_b64encode(b"k" * 32).decode()
        self.patches = [patch.object(ai_configuration_service, "db", self.db), patch.object(encrypted_mongo, "db", self.db),
            patch("app.services.ai.llm_gateway.db", self.db),
            patch.object(ai_configuration_service.settings, "llm_secret_master_key", self.key), patch.object(ai_configuration_service.settings, "openai_api_key", "managed-test-key")]
        for item in self.patches: item.start()

    def tearDown(self):
        for item in reversed(self.patches): item.stop()

    async def test_managed_test_uses_platform_key_and_explains_auth_failure(self):
        payload = AIConfigurationInput(provider_id="managed", mode="MANAGED", model="gpt-4o-mini", api_key="synthetic-project-key")
        with patch.object(ai_configuration_service.provider_registry, "resolve", return_value=Provider(fail=True)) as resolve:
            with self.assertRaises(LLMProviderError) as error:
                await ai_configuration_service.validate_configuration("PRJ1", payload)
        self.assertEqual(resolve.call_args.args[:2], ("openai", "managed-test-key"))
        self.assertEqual(error.exception.code, "AUTHENTICATION_ERROR")
        self.assertIn("platform administrator", str(error.exception))
        self.assertNotIn("managed-test-key", str(error.exception))
        self.assertNotIn("synthetic-project-key", str(error.exception))

    async def test_secret_store_encrypts_and_is_project_bound(self):
        store = EncryptedMongoSecretStore(self.key); ref = await store.put("PRJ1", "sk-secret")
        document = self.db["encrypted_secrets"].documents[0]
        self.assertNotIn("sk-secret", str(document)); self.assertEqual(await store.get("PRJ1", ref), "sk-secret")
        with self.assertRaises(KeyError): await store.get("PRJ2", ref)

    async def test_byok_configuration_stores_only_reference_and_safe_response(self):
        payload = AIConfigurationInput(provider_id="openai", mode="BYOK", model="gpt-4o-mini", api_key="sk-private")
        with patch.object(ai_configuration_service.provider_registry, "resolve", return_value=Provider()):
            response = await ai_configuration_service.activate_configuration("PRJ1", payload, "admin@example.com")
        stored = self.db["ai_configurations"].documents[0]
        self.assertNotIn("api_key", stored); self.assertNotIn("sk-private", str(stored)); self.assertNotIn("credential_ref", response)
        self.assertTrue(response["credential_configured"]); self.assertEqual(response["credential_suffix"], "vate")

    async def test_managed_configuration_never_exposes_platform_key(self):
        payload = AIConfigurationInput(provider_id="managed", mode="MANAGED", model="gpt-4o-mini")
        with (
            patch.object(ai_configuration_service.provider_registry, "resolve", return_value=Provider()) as resolve,
            patch.object(ai_configuration_service, "EncryptedMongoSecretStore", side_effect=AssertionError("Managed mode used SecretStore")),
        ):
            response = await ai_configuration_service.activate_configuration("PRJ1", payload, "admin@example.com")
        self.assertNotIn("managed-test-key", str(response)); self.assertFalse(response["credential_configured"])
        self.assertEqual(resolve.call_args.args[:2], ("openai", "managed-test-key"))

    async def test_managed_frontend_payload_is_accepted_for_test_and_activation(self):
        body = {"provider_id": "managed", "mode": "MANAGED", "model": "gpt-4o-mini", "configuration": {}}
        payload = AIConfigurationInput.model_validate(body)
        self.assertIsNone(payload.api_key)
        with (
            patch.object(ai_configuration_routes, "require_project_admin", new=AsyncMock()),
            patch.object(ai_configuration_routes, "validate_configuration", new=AsyncMock()) as validate,
        ):
            result = await ai_configuration_routes.test_connection("PRJ1", payload, {"email": "admin@example.com"})
        self.assertEqual(result, {"success": True, "code": "CONNECTED"}); validate.assert_awaited_once()
        response = {"project_id": "PRJ1", "provider_id": "managed", "mode": "MANAGED", "model": "gpt-4o-mini",
            "configuration": {}, "status": "ACTIVE", "credential_configured": False, "created_by": "admin@example.com",
            "updated_by": "admin@example.com", "created_at": "now", "updated_at": "now"}
        with (
            patch.object(ai_configuration_routes, "require_project_admin", new=AsyncMock()),
            patch.object(ai_configuration_routes, "activate_configuration", new=AsyncMock(return_value=response)) as activate,
        ):
            self.assertEqual((await ai_configuration_routes.save_and_activate("PRJ1", payload, {"email": "admin@example.com"}))["mode"], "MANAGED")
        activate.assert_awaited_once()

    async def test_openai_and_azure_adapters_validate_with_minimal_requests(self):
        usage = type("Usage", (), {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5})()
        response = type("Completion", (), {"choices": [type("Choice", (), {"message": type("Message", (), {"content": "ok"})()})()], "usage": usage})()
        openai = OpenAIProvider("sk-test", "gpt-test")
        openai.client.chat.completions.create = AsyncMock(return_value=response)
        await openai.validate_connection(); generated = await openai.generate(LLMRequest(prompt="hello"))
        self.assertEqual((generated.provider_id, generated.text, generated.total_tokens), ("openai", "ok", 5))
        structured = LLMRequest(prompt="untrusted", system_prompt="system", response_schema={"type": "object"}, response_schema_name="contract")
        await openai.generate(structured)
        call = openai.client.chat.completions.create.call_args.kwargs
        self.assertEqual(call["messages"], [{"role": "system", "content": "system"}, {"role": "user", "content": "untrusted"}])
        self.assertEqual(call["response_format"]["json_schema"]["name"], "contract")
        azure = AzureOpenAIProvider("key", "https://sample.openai.azure.com", "deployment", "2024-10-21")
        azure.client.chat.completions.create = AsyncMock(return_value=response)
        await azure.validate_connection(); generated = await azure.generate(LLMRequest(prompt="hello"))
        self.assertEqual((generated.provider_id, generated.model), ("azure_openai", "deployment"))

    async def test_openai_luna_uses_responses_with_bounded_output(self):
        provider = OpenAIProvider("sk-test", "gpt-6-luna")
        calls = []

        def respond(request):
            self.assertEqual((request.method, request.url.path), ("POST", "/v1/responses"))
            calls.append(json.loads(request.content))
            return httpx.Response(200, json={
                "model": "gpt-6-luna", "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}],
                "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider.client = AsyncOpenAI(api_key="sk-test", http_client=client)
            await provider.validate_connection()
            result = await provider.generate(LLMRequest(prompt="Example", system_prompt="System", max_tokens=40,
                response_schema={"type": "object"}, spend_reservation_id="reservation", max_retries=0))

        self.assertEqual(calls[0], {"model": "gpt-6-luna", "input": "Reply OK", "instructions": None,
            "reasoning": {"effort": "none"}, "service_tier": "default", "store": False, "max_output_tokens": 16})
        self.assertEqual(calls[1]["max_output_tokens"], 40)
        self.assertEqual(calls[1]["instructions"], "System")
        self.assertEqual(calls[1]["text"]["format"]["type"], "json_schema")
        self.assertTrue(calls[1]["text"]["format"]["strict"])
        self.assertEqual((result.model, result.text, result.input_tokens, result.output_tokens), ("gpt-6-luna", "{}", 10, 2))

    async def test_guarded_luna_validation_admits_responses_output_cap(self):
        payload = AIConfigurationInput(provider_id="managed", mode="MANAGED", model="gpt-6-luna")
        with patch("app.services.ai.managed_spend.guard_active", new=AsyncMock(return_value=True)), \
                patch("app.services.ai.ai_usage_service.AIUsageService.execute", new_callable=AsyncMock) as execute:
            await ai_configuration_service.validate_configuration("PRJ1", payload, actor={"email": "admin@example.com"})
        request = execute.await_args.args[-1]
        self.assertEqual((request.model, request.prompt, request.max_tokens), ("gpt-6-luna", "Reply OK", 16))

    def test_unqualified_managed_model_reports_an_unsupported_model(self):
        from app.services.ai.ai_usage_policy import AIUsageError
        from app.services.ai.managed_spend import qualified_model

        with self.assertRaises(AIUsageError) as error:
            qualified_model("unqualified-model", 40)
        self.assertEqual(error.exception.code, "MANAGED_MODEL_UNSUPPORTED")

    def test_managed_luna_reservation_and_settlement_rates(self):
        from app.config import ManagedSpendSettings, settings
        from app.services.ai.ai_usage_policy import AIUsageError
        from app.services.ai.managed_spend import cost, qualified_model

        limits = ManagedSpendSettings(pricing_revision="test", rates_verified=True,
            per_request_micro_usd=214500, platform_monthly_micro_usd=1000000)
        with patch.object(settings, "managed_spend", limits):
            model, reservation = qualified_model("gpt-6-luna", 6000)
            self.assertEqual(model, "gpt-6-luna")
            self.assertEqual(reservation["reserved_micro_usd"], 214500)
            self.assertEqual(cost(272000, 1000, reservation["rates"]), 27700)
            self.assertEqual(cost(272001, 1000, reservation["rates"]), 55151)
            with self.assertRaises(AIUsageError) as error:
                qualified_model("gpt-6-luna", 6001)
            self.assertEqual(error.exception.code, "MANAGED_REQUEST_BUDGET")

    async def test_managed_default_and_explicit_model_reach_validation_and_generation(self):
        provider = Provider()
        provider.validate_connection = AsyncMock()
        provider.generate = AsyncMock()
        request = LLMRequest(prompt="synthetic", model="unrelated-request-model")
        with patch.object(ai_configuration_service.settings, "managed_ai_model", "gpt-6-luna"), \
                patch("app.services.ai.llm_gateway.db", self.db), \
                patch.object(ai_configuration_service.provider_registry, "resolve", return_value=provider):
            config = self.db["ai_configurations"]
            config.documents.append({"project_id": "PRJ1", "status": "ACTIVE", "mode": "MANAGED", "model": "gpt-4o-mini"})
            await LLMGateway().generate("PRJ1", request)
            self.assertEqual(provider.generate.call_args.args[0].model, "gpt-6-luna")
            default = AIConfigurationInput(provider_id="managed", mode="MANAGED")
            activated = await ai_configuration_service.activate_configuration("PRJ1", default, "admin@example.com")
            provider.validate_connection.assert_awaited_with("gpt-6-luna")
            self.assertTrue(activated["uses_platform_model"])
            explicit = AIConfigurationInput(provider_id="managed", mode="MANAGED", model=" gpt-4o-mini ")
            activated = await ai_configuration_service.activate_configuration("PRJ1", explicit, "admin@example.com")
            provider.validate_connection.assert_awaited_with("gpt-4o-mini")
            self.assertFalse(activated["uses_platform_model"])
            await LLMGateway().generate("PRJ1", request)
            self.assertEqual(provider.generate.call_args.args[0].model, "gpt-4o-mini")

    async def test_phase_c_schema_is_strict_for_openai_and_azure_sdk_shape(self):
        schema = strict_json_schema(TestIntentV1.model_json_schema())
        objects = []
        def collect(node):
            if isinstance(node, dict):
                if node.get("type") == "object": objects.append(node)
                for value in node.values(): collect(value)
            elif isinstance(node, list):
                for value in node: collect(value)
        collect(schema)
        self.assertTrue(objects)
        for node in objects:
            self.assertFalse(node["additionalProperties"])
            self.assertEqual(set(node["required"]), set(node.get("properties", {})))
        self.assertNotIn("default", str(schema))
        self.assertIn({"type": "null"}, schema["properties"]["environment"]["anyOf"])
        self.assertIn({"type": "null"}, schema["properties"]["user_context"]["anyOf"])
        self.assertIn({"type": "null"}, schema["$defs"]["IntentInput"]["properties"]["constraint"]["anyOf"])
        user_context = schema["$defs"]["UserContext"]
        self.assertFalse(user_context["additionalProperties"])
        self.assertEqual(set(user_context["required"]), set(user_context["properties"]))
        self.assertEqual(user_context["properties"]["allowed_roles"]["items"]["type"], "string")
        self.assertEqual(schema["$defs"]["UserContextSelectionType"]["enum"], ["EXACT", "ANY_OF", "UNSPECIFIED"])

        completion = type("Completion", (), {"choices": [type("Choice", (), {"message": type("Message", (), {"content": "{}"})()})()], "usage": None})()
        request = LLMRequest(prompt="bug", system_prompt="system", response_schema=TestIntentV1.model_json_schema(), response_schema_name="test_intent_v1")
        for provider in (OpenAIProvider("key"), AzureOpenAIProvider("key", "https://sample.openai.azure.com", "deployment", "2024-10-21")):
            provider.client.chat.completions.create = AsyncMock(return_value=completion)
            await provider.generate(request)
            kwargs = provider.client.chat.completions.create.call_args.kwargs
            self.assertEqual(kwargs["response_format"]["type"], "json_schema")
            self.assertTrue(kwargs["response_format"]["json_schema"]["strict"])
            self.assertEqual(kwargs["response_format"]["json_schema"]["schema"], schema)

    async def test_failed_switch_preserves_active_configuration_and_secret(self):
        self.db["ai_configurations"].documents.append({"project_id": "PRJ1", "provider_id": "openai", "mode": "BYOK", "credential_ref": "old", "status": "ACTIVE"})
        self.db["encrypted_secrets"].documents.append({"project_id": "PRJ1", "credential_ref": "old", "nonce": "n", "ciphertext": "c"})
        payload = AIConfigurationInput(provider_id="azure_openai", mode="BYOK", configuration={"endpoint": "https://x.openai.azure.com", "deployment": "d", "api_version": "2024-10-21"}, api_key="bad-key")
        with patch.object(ai_configuration_service.provider_registry, "resolve", return_value=Provider(fail=True)):
            with self.assertRaises(LLMProviderError): await ai_configuration_service.activate_configuration("PRJ1", payload, "admin@example.com")
        self.assertEqual(self.db["ai_configurations"].documents[0]["provider_id"], "openai")
        self.assertEqual(len(self.db["encrypted_secrets"].documents), 1)

    async def test_unconfigured_project_resolves_managed_without_persisting_or_testing(self):
        with patch("app.services.ai.llm_gateway.db", self.db), patch("app.services.ai.llm_gateway.provider_registry.resolve", return_value=Provider()) as resolve:
            context = await LLMGateway().resolve("PRJ1", LLMRequest(prompt="synthetic", system_prompt="system"))
        self.assertEqual(context.mode, "MANAGED")
        self.assertEqual(resolve.call_args.args[:2], ("openai", "managed-test-key"))
        self.assertEqual(self.db["ai_configurations"].documents, [])

    async def test_successful_switch_replaces_secret_and_gateway_resolves_project_provider(self):
        with patch.object(ai_configuration_service.provider_registry, "resolve", return_value=Provider()):
            first = AIConfigurationInput(provider_id="openai", mode="BYOK", model="gpt-4o-mini", api_key="first-key")
            await ai_configuration_service.activate_configuration("PRJ1", first, "admin@example.com")
            second = AIConfigurationInput(provider_id="azure_openai", mode="BYOK", configuration={"endpoint": "https://x.openai.azure.com", "deployment": "dep", "api_version": "2024-10-21"}, api_key="second-key")
            await ai_configuration_service.activate_configuration("PRJ1", second, "admin@example.com")
        self.assertEqual(len(self.db["encrypted_secrets"].documents), 1)
        with patch("app.services.ai.llm_gateway.db", self.db), patch("app.services.ai.llm_gateway.provider_registry.resolve", return_value=Provider()) as resolve:
            await LLMGateway().generate("PRJ1", LLMRequest(prompt="hello"))
        self.assertEqual(resolve.call_args.args[0], "azure_openai"); self.assertEqual(resolve.call_args.args[1], "second-key")

    async def test_project_authorization_admin_tester_and_unrelated_user(self):
        admin, tester, other = {"email": "admin@example.com"}, {"email": "tester@example.com"}, {"email": "other@example.com"}
        with patch.object(ai_configuration_routes, "require_project_admin", new=AsyncMock()):
            with patch.object(ai_configuration_routes, "activate_configuration", new=AsyncMock(return_value={"ok": True})):
                await ai_configuration_routes.save_and_activate("PRJ1", AIConfigurationInput(provider_id="managed", mode="MANAGED", model="gpt-4o-mini"), admin)
        denied = AsyncMock(side_effect=HTTPException(403, "Project administrator access required"))
        with patch.object(ai_configuration_routes, "require_project_admin", new=denied):
            with self.assertRaises(HTTPException): await ai_configuration_routes.save_and_activate("PRJ1", AIConfigurationInput(provider_id="managed", mode="MANAGED", model="gpt-4o-mini"), tester)
        hidden = AsyncMock(side_effect=HTTPException(404, "Project not found or access denied"))
        with patch.object(ai_configuration_routes, "require_project_member", new=hidden):
            with self.assertRaises(HTTPException): await ai_configuration_routes.read_configuration("PRJ1", other)

    def test_registry_and_normalized_errors(self):
        registry = ProviderRegistry(); factory = Mock(return_value=Provider()); registry.register("future", factory)
        self.assertIsInstance(registry.resolve("future", "secret", "model", {}), Provider)
        error = type("AuthenticationError", (Exception,), {"status_code": 401})("secret must not leak")
        normalized = normalize_provider_error(error)
        self.assertEqual(normalized.code, "AUTHENTICATION_ERROR"); self.assertNotIn("secret", str(normalized))
        self.assertEqual(ai_configuration_service.public_error(normalized).status_code, 400)
        request_error = type("BadRequestError", (Exception,), {
            "status_code": 400,
            "body": {"error": {"type": "invalid_request_error", "code": "invalid_json_schema", "param": "response_format"}},
        })("raw provider detail must not leak")
        request_error.request_id = "req_synthetic123"
        normalized = normalize_provider_error(request_error)
        self.assertEqual(normalized.code, "PROVIDER_REQUEST_INVALID")
        self.assertEqual(normalized.provider_error_param, "response_format")
        self.assertEqual(normalized.provider_request_id, "req_synthetic123")
        self.assertNotIn("raw provider detail", str(normalized))
        self.assertNotIn("req_synthetic123", str(ai_configuration_service.public_error(normalized).detail))
        request_error.request_id = "req_invalid\nunsafe log content"
        self.assertIsNone(normalize_provider_error(request_error).provider_request_id)

    def test_configuration_rejects_secret_inside_generic_configuration(self):
        with self.assertRaises(ValueError): AIConfigurationInput(provider_id="openai", mode="BYOK", model="gpt", configuration={"access_token": "bad"}, api_key="good")


if __name__ == "__main__": unittest.main()
