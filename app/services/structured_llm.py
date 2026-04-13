from __future__ import annotations

import json
from abc import ABC, abstractmethod

from pydantic import BaseModel

from app.core.config import (
    ANTHROPIC_API_KEY,
    ANTHROPIC_MODEL,
    LLM_PROVIDER,
    OPENAI_API_KEY,
    OPENAI_MODEL,
)

try:
    from anthropic import Anthropic
except ImportError:  # pragma: no cover
    Anthropic = None

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None


class StructuredLLMProvider(ABC):
    provider_name: str

    @property
    @abstractmethod
    def enabled(self) -> bool: ...

    @abstractmethod
    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[BaseModel],
    ) -> BaseModel | None: ...


class AnthropicStructuredProvider(StructuredLLMProvider):
    provider_name = "anthropic"

    def __init__(self) -> None:
        self._enabled = bool(ANTHROPIC_API_KEY and Anthropic)
        self._client = Anthropic(api_key=ANTHROPIC_API_KEY) if self._enabled else None

    @property
    def enabled(self) -> bool:
        return self._enabled

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[BaseModel],
    ) -> BaseModel | None:
        if not self._client:
            return None

        schema = response_model.model_json_schema()
        message = self._client.messages.create(
            model=ANTHROPIC_MODEL,
            max_tokens=1400,
            system=system_prompt,
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Return JSON only.\n"
                        f"Schema:\n{json.dumps(schema, indent=2)}\n\n"
                        f"Input:\n{user_prompt}"
                    ),
                }
            ],
        )
        text_blocks = [
            block.text
            for block in getattr(message, "content", [])
            if getattr(block, "type", None) == "text"
        ]
        if not text_blocks:
            return None
        return response_model.model_validate_json("".join(text_blocks))


class OpenAIStructuredProvider(StructuredLLMProvider):
    provider_name = "openai"

    def __init__(self) -> None:
        self._enabled = bool(OPENAI_API_KEY and OpenAI)
        self._client = OpenAI(api_key=OPENAI_API_KEY) if self._enabled else None

    @property
    def enabled(self) -> bool:
        return self._enabled

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[BaseModel],
    ) -> BaseModel | None:
        if not self._client:
            return None

        schema = response_model.model_json_schema()
        response = self._client.responses.create(
            model=OPENAI_MODEL,
            input=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": (
                        "Return JSON only.\n"
                        f"Schema:\n{json.dumps(schema, indent=2)}\n\n"
                        f"Input:\n{user_prompt}"
                    ),
                },
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": response_model.__name__,
                    "schema": schema,
                }
            },
        )
        output_text = getattr(response, "output_text", None)
        if not output_text:
            return None
        return response_model.model_validate_json(output_text)


class StructuredLLMClient:
    def __init__(self) -> None:
        self._provider = self._resolve_provider()

    @property
    def enabled(self) -> bool:
        return self._provider is not None and self._provider.enabled

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name if self._provider else "none"

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[BaseModel],
    ) -> BaseModel | None:
        if not self._provider:
            return None
        return self._provider.generate_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=response_model,
        )

    def _resolve_provider(self) -> StructuredLLMProvider | None:
        preferred = LLM_PROVIDER.lower().strip()
        providers: list[StructuredLLMProvider] = []
        if preferred in {"auto", "anthropic"}:
            providers.append(AnthropicStructuredProvider())
        if preferred in {"auto", "openai"}:
            providers.append(OpenAIStructuredProvider())

        if preferred not in {"auto", "anthropic", "openai", ""}:
            return None

        for provider in providers:
            if provider.enabled:
                return provider
        return providers[0] if providers else None
