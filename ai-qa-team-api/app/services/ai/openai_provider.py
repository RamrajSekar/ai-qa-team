from openai import AsyncOpenAI

from app.services.ai.base_provider import BaseAIProvider, LLMRequest, LLMResponse, normalized_token_usage, strict_json_schema
from app.services.ai.provider_errors import normalize_provider_error


def completion_parameters(model: str, temperature: float, max_tokens: int | None) -> dict:
    if model == "gpt-6-luna":
        parameters: dict[str, str | int] = {"service_tier": "default", "reasoning_effort": "none"}
        if max_tokens is not None:
            parameters["max_completion_tokens"] = max_tokens
        return parameters
    return {"temperature": temperature, **({"max_tokens": max_tokens} if max_tokens else {})}


class OpenAIProvider(BaseAIProvider):
    provider_id = "openai"

    def __init__(self, api_key: str, default_model: str = "gpt-4o-mini"):
        self.client = AsyncOpenAI(api_key=api_key)
        self.default_model = default_model

    async def generate(self, request: LLMRequest) -> LLMResponse:
        model = request.model or self.default_model
        try:
            messages = []
            if request.system_prompt:
                messages.append({"role": "system", "content": request.system_prompt})
            messages.append({"role": "user", "content": request.prompt})
            client = self.client.with_options(max_retries=request.max_retries) if request.max_retries is not None else self.client
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                **completion_parameters(model, request.temperature, request.max_tokens),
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

    async def validate_connection(self, model: str | None = None) -> None:
        resolved_model = model or self.default_model
        try:
            await self.client.chat.completions.create(
                model=resolved_model,
                messages=[{"role": "user", "content": "Reply OK"}],
                **completion_parameters(resolved_model, 0, 2),
            )
        except Exception as exc:
            raise normalize_provider_error(exc) from None
