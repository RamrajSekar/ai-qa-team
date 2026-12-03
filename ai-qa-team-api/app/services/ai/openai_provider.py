from openai import AsyncOpenAI

from app.services.ai.base_provider import BaseAIProvider, LLMRequest, LLMResponse, normalized_token_usage, strict_json_schema
from app.services.ai.provider_errors import normalize_provider_error


RESPONSES_MODEL = "gpt-6-luna"


def openai_connection_test_request(model: str) -> LLMRequest:
    # Responses requires at least 16 output tokens. Set the cap before spend admission.
    return LLMRequest(prompt="Reply OK", model=model, max_tokens=16 if model == RESPONSES_MODEL else 2)


class OpenAIProvider(BaseAIProvider):
    provider_id = "openai"

    def __init__(self, api_key: str, default_model: str = "gpt-4o-mini"):
        self.client = AsyncOpenAI(api_key=api_key)
        self.default_model = default_model

    async def generate(self, request: LLMRequest) -> LLMResponse:
        model = request.model or self.default_model
        try:
            client = self.client.with_options(max_retries=request.max_retries) if request.max_retries is not None else self.client
            if model == RESPONSES_MODEL:
                return await self._generate_response(client, model, request)
            messages = []
            if request.system_prompt:
                messages.append({"role": "system", "content": request.system_prompt})
            messages.append({"role": "user", "content": request.prompt})
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=request.temperature,
                **({"max_tokens": request.max_tokens} if request.max_tokens else {}),
                **({"response_format": {"type": "json_schema", "json_schema": {
                    "name": request.response_schema_name or "structured_response",
                    "strict": True, "schema": strict_json_schema(request.response_schema),
                }}} if request.response_schema else {}),
            )
            input_tokens, output_tokens, total_tokens = normalized_token_usage(response)
            return LLMResponse(
                text=response.choices[0].message.content or "", provider_id=self.provider_id,
                model=(getattr(response, "model", "") or "") if request.spend_reservation_id else model,
                input_tokens=input_tokens, output_tokens=output_tokens, total_tokens=total_tokens,
            )
        except Exception as exc:
            raise normalize_provider_error(exc) from None

    async def _generate_response(self, client: AsyncOpenAI, model: str, request: LLMRequest) -> LLMResponse:
        response = await client.responses.create(
            model=model,
            input=request.prompt,
            instructions=request.system_prompt,
            max_output_tokens=request.max_tokens,
            reasoning={"effort": "none"},
            service_tier="default",
            store=False,
            **({"text": {"format": {
                "type": "json_schema",
                "name": request.response_schema_name or "structured_response",
                "strict": True,
                "schema": strict_json_schema(request.response_schema),
            }}} if request.response_schema else {}),
        )
        input_tokens, output_tokens, total_tokens = normalized_token_usage(response)
        # Keep usage for settlement and never pass partial output to structured generation callers.
        return LLMResponse(
            text=response.output_text if response.status == "completed" else "",
            provider_id=self.provider_id,
            model=(response.model or "") if request.spend_reservation_id else model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )

    async def validate_connection(self, model: str | None = None) -> None:
        resolved_model = model or self.default_model
        request = openai_connection_test_request(resolved_model)
        if resolved_model == RESPONSES_MODEL:
            await self.generate(request)
            return
        try:
            await self.client.chat.completions.create(
                model=resolved_model,
                messages=[{"role": "user", "content": request.prompt}],
                temperature=0,
                max_tokens=request.max_tokens,
            )
        except Exception as exc:
            raise normalize_provider_error(exc) from None
