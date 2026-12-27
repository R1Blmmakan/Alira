from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
import inspect
import json
import logging
import re
from typing import Any, Protocol, runtime_checkable
import uuid

from google import genai
from google.genai import types as genai_types
import openai

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

DEFAULT_LLM_TIMEOUT_SECONDS = 15.0
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_DEPRECATED_GEMINI_PREFIXES = ("gemini-2.5-", "gemini-2.0-", "gemini-1.5-")
_MAX_ERROR_LENGTH = 240

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAQ\.[A-Za-z0-9._-]+"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bsk-or-[A-Za-z0-9._-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9._-]{10,}"),
    re.compile(r"(?i)\bBearer\s+\S+"),
    re.compile(
        r"""(?i)\b(?:api[_-]?key|x-goog-api-key|authorization|key)\s*[:=]\s*['"]?[^\s'",}]+"""
    ),
)


def sanitize_text(raw: str, extra_secrets: Sequence[str] = ()) -> str:
    """Redact API keys, auth headers, and secret tokens from any diagnostic text."""
    text = raw
    for secret in sorted((s for s in extra_secrets if s), key=len, reverse=True):
        if secret in text:
            text = text.replace(secret, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text[:_MAX_ERROR_LENGTH]


def sanitize_exception(exc: BaseException, extra_secrets: Sequence[str] = ()) -> str:
    """Format an exception class and message with all secret values redacted."""
    raw = str(exc).strip()
    label = type(exc).__name__
    if not raw:
        return label
    cleaned = sanitize_text(raw, extra_secrets=extra_secrets)
    return f"{label}: {cleaned}"[:_MAX_ERROR_LENGTH]


class AllProvidersExhaustedError(RuntimeError):
    """Raised when every configured LLM provider fails; carries sanitized reasons only."""

    def __init__(
        self,
        failures: Sequence[tuple[str, str]],
        extra_secrets: Sequence[str] = (),
    ) -> None:
        self.failures: list[tuple[str, str]] = [
            (label, sanitize_text(reason, extra_secrets=extra_secrets))
            for label, reason in failures
        ]
        summary = "; ".join(f"{label} -> {reason}" for label, reason in self.failures)
        if not summary:
            summary = "no LLM providers configured"
        super().__init__(f"All LLM providers exhausted: {summary}")


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any]
    thought_signature: bytes | None = field(default=None, repr=False)


@dataclass
class LLMResponse:
    provider_label: str
    text: str | None
    tool_calls: list[ToolCallRequest]


@runtime_checkable
class LLMProvider(Protocol):
    label: str

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_instruction: str,
    ) -> LLMResponse: ...


def _validate_gemini_model(model: str) -> None:
    normalized = model.strip().lower()
    if any(normalized.startswith(prefix) for prefix in _DEPRECATED_GEMINI_PREFIXES):
        raise ValueError(
            f"Model {model!r} is deprecated and forbidden. Use gemini-helium or gemini-3.5-flash-lite."
        )


def _to_gemini_tools(tools: list[dict[str, Any]]) -> list[genai_types.Tool] | None:
    if not tools:
        return None
    declarations = [
        genai_types.FunctionDeclaration(
            name=tool["name"],
            description=tool.get("description", ""),
            parameters_json_schema=tool.get("parameters", {"type": "object", "properties": {}}),
        )
        for tool in tools
    ]
    return [genai_types.Tool(function_declarations=declarations)]


def _parse_tool_response_payload(content: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        return content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
            return parsed if isinstance(parsed, dict) else {"result": parsed}
        except json.JSONDecodeError:
            return {"result": content}
    return {"result": str(content)}


def _to_gemini_contents(messages: list[dict[str, Any]]) -> list[genai_types.Content]:
    contents: list[genai_types.Content] = []
    pending_tool_parts: list[genai_types.Part] = []

    def _flush_tool_parts() -> None:
        if pending_tool_parts:
            contents.append(genai_types.Content(role="user", parts=list(pending_tool_parts)))
            pending_tool_parts.clear()

    for msg in messages:
        role = msg.get("role")
        if role == "tool":
            payload = _parse_tool_response_payload(msg.get("content", "{}"))
            pending_tool_parts.append(
                genai_types.Part.from_function_response(
                    name=str(msg.get("name", "")),
                    response=payload,
                    id=msg.get("tool_call_id"),
                )
            )
            continue

        _flush_tool_parts()
        if role == "user":
            contents.append(
                genai_types.Content(
                    role="user",
                    parts=[genai_types.Part(text=str(msg.get("content", "")))],
                )
            )
        elif role == "assistant":
            parts: list[genai_types.Part] = []
            text = msg.get("content")
            if text:
                parts.append(genai_types.Part(text=str(text)))
            for tc in msg.get("tool_calls") or []:
                parts.append(
                    genai_types.Part(
                        function_call=genai_types.FunctionCall(
                            id=tc.get("id"),
                            name=str(tc["name"]),
                            args=dict(tc.get("arguments") or {}),
                        ),
                        thought_signature=tc.get("thought_signature"),
                    )
                )
            if parts:
                contents.append(genai_types.Content(role="model", parts=parts))

    _flush_tool_parts()
    return contents


class GoogleGenAIProvider:
    """Google GenAI SDK provider auto-detecting Vertex AI Express Mode (AQ.) vs AI Studio (AIza)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        label: str,
        timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS,
        client: Any | None = None,
    ) -> None:
        cleaned_key = api_key.strip()
        if client is None and not cleaned_key:
            raise ValueError("GoogleGenAIProvider requires a non-empty api_key.")
        _validate_gemini_model(model)

        self._api_key = cleaned_key
        self.vertexai = cleaned_key.startswith("AQ.")
        self.model = model
        self.label = label
        self.timeout_seconds = timeout_seconds

        if client is not None:
            self._client = client
        else:
            http_options = genai_types.HttpOptions(
                timeout=max(1000, int(timeout_seconds * 1000))
            )
            if self.vertexai:
                self._client = genai.Client(
                    vertexai=True,
                    api_key=cleaned_key,
                    http_options=http_options,
                )
            else:
                self._client = genai.Client(
                    api_key=cleaned_key,
                    http_options=http_options,
                )

    def __repr__(self) -> str:
        return (
            f"GoogleGenAIProvider(label={self.label!r}, model={self.model!r}, "
            f"vertexai={self.vertexai!r})"
        )

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_instruction: str,
    ) -> LLMResponse:
        config = genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=_to_gemini_tools(tools),
            temperature=0.2,
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
        )
        contents = _to_gemini_contents(messages)
        response = await asyncio.wait_for(
            self._client.aio.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            ),
            timeout=self.timeout_seconds,
        )

        candidates = getattr(response, "candidates", None) or []
        if not candidates or getattr(candidates[0], "content", None) is None:
            raise RuntimeError("Empty candidate response from Google GenAI provider.")
        parts = getattr(candidates[0].content, "parts", None) or []

        text_chunks: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        for part in parts:
            if getattr(part, "thought", False):
                continue
            fc = getattr(part, "function_call", None)
            if fc is not None and getattr(fc, "name", None):
                raw_args = getattr(fc, "args", None)
                args_dict = dict(raw_args) if isinstance(raw_args, dict) else {}
                tc_id = getattr(fc, "id", None) or f"call_{uuid.uuid4().hex[:12]}"
                tool_calls.append(
                    ToolCallRequest(
                        id=str(tc_id),
                        name=str(fc.name),
                        arguments=args_dict,
                        thought_signature=getattr(part, "thought_signature", None),
                    )
                )
            elif getattr(part, "text", None):
                text_chunks.append(str(part.text))

        text_out = "\n".join(text_chunks).strip() or None
        return LLMResponse(
            provider_label=self.label,
            text=text_out,
            tool_calls=tool_calls,
        )

    async def aclose(self) -> None:
        """Close underlying Google GenAI async and sync clients cleanly."""
        aio = getattr(self._client, "aio", None)
        aio_close = getattr(aio, "aclose", None)
        if callable(aio_close):
            result = aio_close()
            if inspect.isawaitable(result):
                await result
        sync_close = getattr(self._client, "close", None)
        if callable(sync_close):
            result = sync_close()
            if inspect.isawaitable(result):
                await result


def _to_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    if not tools:
        return None
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool.get("description", ""),
                "parameters": tool.get("parameters", {"type": "object", "properties": {}}),
            },
        }
        for tool in tools
    ]


def _to_openai_messages(
    messages: list[dict[str, Any]],
    system_instruction: str,
) -> list[dict[str, Any]]:
    oai_messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_instruction}
    ]
    for msg in messages:
        role = msg.get("role")
        if role == "user":
            oai_messages.append({"role": "user", "content": str(msg.get("content", ""))})
        elif role == "assistant":
            entry: dict[str, Any] = {"role": "assistant"}
            tool_calls = msg.get("tool_calls") or []
            entry["content"] = msg.get("content")
            if tool_calls:
                entry["tool_calls"] = [
                    {
                        "id": str(tc["id"]),
                        "type": "function",
                        "function": {
                            "name": str(tc["name"]),
                            "arguments": json.dumps(tc.get("arguments") or {}),
                        },
                    }
                    for tc in tool_calls
                ]
            oai_messages.append(entry)
        elif role == "tool":
            oai_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(msg["tool_call_id"]),
                    "name": str(msg["name"]),
                    "content": str(msg.get("content", "{}")),
                }
            )
    return oai_messages


class OpenAICompatibleProvider:
    """AsyncOpenAI-backed provider for Groq and OpenRouter endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        label: str,
        timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS,
        client: Any | None = None,
    ) -> None:
        cleaned_key = api_key.strip()
        if client is None and not cleaned_key:
            raise ValueError("OpenAICompatibleProvider requires a non-empty api_key.")
        self._api_key = cleaned_key
        self.base_url = base_url
        self.model = model
        self.label = label
        self.timeout_seconds = timeout_seconds

        if client is not None:
            self._client = client
        else:
            self._client = openai.AsyncOpenAI(
                api_key=cleaned_key,
                base_url=base_url,
                timeout=timeout_seconds,
                max_retries=0,
            )

    def __repr__(self) -> str:
        return (
            f"OpenAICompatibleProvider(label={self.label!r}, model={self.model!r}, "
            f"base_url={self.base_url!r})"
        )

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_instruction: str,
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": _to_openai_messages(messages, system_instruction),
            "temperature": 0.2,
        }
        oai_tools = _to_openai_tools(tools)
        if oai_tools:
            kwargs["tools"] = oai_tools
            kwargs["tool_choice"] = "auto"

        response = await asyncio.wait_for(
            self._client.chat.completions.create(**kwargs),
            timeout=self.timeout_seconds,
        )

        choices = getattr(response, "choices", None) or []
        if not choices or getattr(choices[0], "message", None) is None:
            raise RuntimeError("Empty choice response from OpenAI-compatible provider.")
        message = choices[0].message

        tool_calls: list[ToolCallRequest] = []
        for tc in getattr(message, "tool_calls", None) or []:
            fn = getattr(tc, "function", None)
            if fn is None or not getattr(fn, "name", None):
                continue
            raw_args = getattr(fn, "arguments", "") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Malformed tool arguments JSON for {fn.name}") from exc
            if not isinstance(parsed_args, dict):
                raise RuntimeError(f"Tool arguments for {fn.name} must be a JSON object")
            tc_id = getattr(tc, "id", None) or f"call_{uuid.uuid4().hex[:12]}"
            tool_calls.append(
                ToolCallRequest(
                    id=str(tc_id),
                    name=str(fn.name),
                    arguments=parsed_args,
                )
            )

        raw_content = getattr(message, "content", None)
        text_out = str(raw_content).strip() or None if raw_content is not None else None
        return LLMResponse(
            provider_label=self.label,
            text=text_out,
            tool_calls=tool_calls,
        )

    async def aclose(self) -> None:
        """Close underlying AsyncOpenAI HTTP client cleanly."""
        close = getattr(self._client, "close", None)
        if callable(close):
            result = close()
            if inspect.isawaitable(result):
                await result


class MultiProviderLLMClient:
    """Ordered multi-provider failover wrapper with strict secret sanitization."""

    def __init__(self, providers: Sequence[LLMProvider]) -> None:
        self.providers: list[LLMProvider] = list(providers)

    @property
    def configured_labels(self) -> list[str]:
        return [provider.label for provider in self.providers]

    def _collect_secrets(self) -> list[str]:
        secrets: list[str] = []
        for provider in self.providers:
            key = getattr(provider, "_api_key", "")
            if isinstance(key, str) and key.strip():
                secrets.append(key.strip())
        return secrets

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        system_instruction: str,
    ) -> LLMResponse:
        secrets = self._collect_secrets()
        if not self.providers:
            raise AllProvidersExhaustedError(
                [("none", "No LLM providers configured")],
                extra_secrets=secrets,
            )

        failures: list[tuple[str, str]] = []
        for provider in self.providers:
            try:
                return await provider.chat_with_tools(
                    messages=messages,
                    tools=tools,
                    system_instruction=system_instruction,
                )
            except Exception as exc:
                reason = sanitize_exception(exc, extra_secrets=secrets)
                logger.warning("LLM provider %s failed; failing over (%s)", provider.label, reason)
                failures.append((provider.label, reason))

        raise AllProvidersExhaustedError(failures, extra_secrets=secrets)

    async def aclose(self) -> None:
        """Close every provider that exposes an aclose() hook."""
        secrets = self._collect_secrets()
        for provider in self.providers:
            close = getattr(provider, "aclose", None)
            if not callable(close):
                continue
            try:
                result = close()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                reason = sanitize_exception(exc, extra_secrets=secrets)
                logger.warning("Failed to close LLM provider %s (%s)", provider.label, reason)


def build_default_llm_client(settings: Settings | None = None) -> MultiProviderLLMClient:
    """Build ordered failover chain: Gemini keys x models -> Groq models -> OpenRouter free."""
    cfg = settings or get_settings()
    timeout_s = cfg.llm_timeout_seconds
    providers: list[LLMProvider] = []

    gemini_models: list[str] = []
    for model in (cfg.gemini_primary_model.strip(), cfg.gemini_fallback_model.strip()):
        if model and model not in gemini_models:
            gemini_models.append(model)

    for idx, api_key in enumerate(cfg.gemini_api_keys_list, start=1):
        for model in gemini_models:
            providers.append(
                GoogleGenAIProvider(
                    api_key=api_key,
                    model=model,
                    label=f"gemini-{idx}:{model}",
                    timeout_seconds=timeout_s,
                )
            )

    groq_key = cfg.groq_api_key.strip()
    if groq_key:
        groq_models: list[str] = []
        for model in (cfg.groq_primary_model.strip(), cfg.groq_fallback_model.strip()):
            if model and model not in groq_models:
                groq_models.append(model)
        for model in groq_models:
            providers.append(
                OpenAICompatibleProvider(
                    api_key=groq_key,
                    base_url=GROQ_BASE_URL,
                    model=model,
                    label=f"groq:{model}",
                    timeout_seconds=timeout_s,
                )
            )

    openrouter_key = cfg.openrouter_api_key.strip()
    openrouter_model = cfg.openrouter_model.strip()
    if openrouter_key and openrouter_model:
        providers.append(
            OpenAICompatibleProvider(
                api_key=openrouter_key,
                base_url=OPENROUTER_BASE_URL,
                model=openrouter_model,
                label=f"openrouter:{openrouter_model}",
                timeout_seconds=timeout_s,
            )
        )

    return MultiProviderLLMClient(providers)
