import asyncio
import json
import random
from dataclasses import dataclass
from typing import Literal, Protocol

from groq import APIConnectionError, APIStatusError, APITimeoutError, AsyncGroq, RateLimitError

from app.core.config import get_settings
from app.core.exceptions import AppError

ModelTier = Literal["router", "reasoning"]


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int


class LLMProvider(Protocol):
    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "reasoning",
        max_tokens: int = 400,
        temperature: float = 0.1,
    ) -> LLMResult: ...

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "router",
        max_tokens: int = 300,
    ) -> tuple[dict, LLMResult]: ...


class GroqLLMProvider:
    def __init__(self) -> None:
        settings = get_settings()
        self._settings = settings
        self._client = (
            AsyncGroq(api_key=settings.groq_api_key, timeout=settings.llm_timeout_seconds)
            if settings.groq_api_key
            else None
        )

    def _select_model(self, tier: ModelTier) -> str:
        if tier == "router":
            return self._settings.groq_router_model
        return self._settings.groq_reasoning_model

    async def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "reasoning",
        max_tokens: int = 400,
        temperature: float = 0.1,
    ) -> LLMResult:
        if self._client is None:
            raise AppError("LLM_UNCONFIGURED", "GROQ_API_KEY is not configured.", status_code=503)

        model = self._select_model(tier)
        last_exc: Exception | None = None

        for attempt in range(self._settings.llm_max_retries + 1):
            try:
                response = await self._client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                choice = response.choices[0].message.content or ""
                usage = response.usage
                return LLMResult(
                    text=choice.strip(),
                    model=model,
                    prompt_tokens=usage.prompt_tokens if usage else 0,
                    completion_tokens=usage.completion_tokens if usage else 0,
                )
            except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
                last_exc = exc
            except APIStatusError as exc:
                if exc.status_code < 500:
                    raise AppError("LLM_REQUEST_FAILED", "Model provider rejected request.", 502) from exc
                last_exc = exc

            if attempt < self._settings.llm_max_retries:
                backoff = (0.5 * (2**attempt)) + random.uniform(0.0, 0.3)
                await asyncio.sleep(backoff)

        raise AppError("LLM_UNAVAILABLE", "AI model is temporarily unavailable.", 503) from last_exc

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tier: ModelTier = "router",
        max_tokens: int = 300,
    ) -> tuple[dict, LLMResult]:
        if self._client is None:
            raise AppError("LLM_UNCONFIGURED", "GROQ_API_KEY is not configured.", status_code=503)

        model = self._select_model(tier)
        last_exc: Exception | None = None

        for attempt in range(self._settings.llm_max_retries + 1):
            try:
                response = await self._client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    max_tokens=max_tokens,
                    temperature=0.0,
                    response_format={"type": "json_object"},
                )
                raw_text = (response.choices[0].message.content or "{}").strip()
                parsed = _parse_json_object(raw_text)
                usage = response.usage
                return parsed, LLMResult(
                    text=raw_text,
                    model=model,
                    prompt_tokens=usage.prompt_tokens if usage else 0,
                    completion_tokens=usage.completion_tokens if usage else 0,
                )
            except (RateLimitError, APITimeoutError, APIConnectionError, ValueError) as exc:
                last_exc = exc
            except APIStatusError as exc:
                if exc.status_code < 500:
                    raise AppError("LLM_REQUEST_FAILED", "Model provider rejected request.", 502) from exc
                last_exc = exc

            if attempt < self._settings.llm_max_retries:
                backoff = (0.5 * (2**attempt)) + random.uniform(0.0, 0.3)
                await asyncio.sleep(backoff)

        raise AppError("LLM_UNAVAILABLE", "AI model is temporarily unavailable.", 503) from last_exc


def _parse_json_object(raw: str) -> dict:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].strip()
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object from LLM.")
    return data


def get_llm_provider() -> LLMProvider:
    return GroqLLMProvider()