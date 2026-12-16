"""LLM client abstraction. `AnthropicLLM` is the real client; `ScriptedLLM` is the test double."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

TextCallback = Callable[[str], Awaitable[None]]


@dataclass
class LLMResponse:
    content: list[dict[str, Any]]
    stop_reason: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    model: str = ""


class LLMClient(Protocol):
    async def complete(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice_none: bool = False,
        on_text: TextCallback | None = None,
    ) -> LLMResponse: ...


class LLMUnavailableError(RuntimeError):
    """The LLM could not be reached or rejected the request (auth, rate limit, server error)."""


class AnthropicLLM:
    """Streams each step from the Messages API (beta endpoint for server-side refusal fallback)."""

    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(
        self,
        model: str,
        max_tokens: int = 16000,
        effort: str | None = "medium",
        refusal_fallback: bool = True,
        api_key: str | None = None,
        http_client: Any = None,
        max_retries: int | None = None,
    ) -> None:
        self.model = model
        self.http_client = http_client
        self.max_retries = max_retries
        self.max_tokens = max_tokens
        self.effort = effort or None
        self.refusal_fallback = refusal_fallback
        self.api_key = api_key
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            import anthropic

            kwargs: dict[str, Any] = {}
            if self.api_key:
                kwargs["api_key"] = self.api_key
            if self.http_client is not None:
                kwargs["http_client"] = self.http_client
            if self.max_retries is not None:
                kwargs["max_retries"] = self.max_retries
            # Without api_key the SDK resolves ANTHROPIC_API_KEY / `ant auth login` credentials itself.
            self._client = anthropic.AsyncAnthropic(**kwargs)
        return self._client

    async def complete(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice_none: bool = False,
        on_text: TextCallback | None = None,
    ) -> LLMResponse:
        import anthropic

        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": messages,
            # Auto-cache the stable prefix (tools + system + earlier turns).
            "cache_control": {"type": "ephemeral"},
        }
        if tools:
            params["tools"] = [{**t, "eager_input_streaming": True} for t in tools]
            if tool_choice_none:
                params["tool_choice"] = {"type": "none"}
        if self.effort:
            params["output_config"] = {"effort": self.effort}
        if self.refusal_fallback:
            params["betas"] = [self.FALLBACK_BETA]
            params["fallbacks"] = "default"
        try:
            async with self._get_client().beta.messages.stream(**params) as stream:
                async for event in stream:
                    if event.type == "text" and on_text is not None:
                        await on_text(event.text)
                final = await stream.get_final_message()
        except anthropic.APIConnectionError as exc:
            raise LLMUnavailableError("connection") from exc
        except anthropic.APIStatusError as exc:
            raise LLMUnavailableError(f"status {exc.status_code}") from exc
        except anthropic.CredentialsError as exc:
            raise LLMUnavailableError(
                "no credentials: set ANTHROPIC_API_KEY or run `ant auth login`"
            ) from exc
        except TypeError as exc:
            # The SDK raises TypeError when no credentials can be resolved.
            if "authentication" in str(exc).lower():
                raise LLMUnavailableError(
                    "no credentials: set ANTHROPIC_API_KEY or run `ant auth login`"
                ) from exc
            raise
        usage = final.usage
        return LLMResponse(
            content=[block.to_dict() for block in final.content],
            stop_reason=final.stop_reason or "end_turn",
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_input_tokens or 0,
            cache_write_tokens=usage.cache_creation_input_tokens or 0,
            model=final.model,
        )


@dataclass
class ScriptedLLM:
    """Test double: returns scripted responses in order and records every request."""

    responses: Sequence[LLMResponse]
    requests: list[dict[str, Any]] = field(default_factory=list)

    async def complete(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice_none: bool = False,
        on_text: TextCallback | None = None,
    ) -> LLMResponse:
        import copy

        self.requests.append(
            {
                "system": system,
                "messages": copy.deepcopy(messages),
                "tools": [t["name"] for t in tools],
                "tool_choice_none": tool_choice_none,
            }
        )
        if len(self.requests) > len(self.responses):
            raise AssertionError(f"ScriptedLLM ran out of responses at call {len(self.requests)}")
        response = self.responses[len(self.requests) - 1]
        if on_text is not None:
            for block in response.content:
                if block.get("type") == "text":
                    await on_text(block["text"])
        return response


def text_response(text: str) -> LLMResponse:
    return LLMResponse(content=[{"type": "text", "text": text}], stop_reason="end_turn")


def tool_response(*calls: tuple[str, dict[str, Any]], text: str | None = None) -> LLMResponse:
    content: list[dict[str, Any]] = [{"type": "text", "text": text}] if text else []
    for i, (name, args) in enumerate(calls):
        content.append(
            {
                "type": "tool_use",
                "id": f"toolu_{name}_{i}_{abs(hash(str(args))) % 10**6}",
                "name": name,
                "input": args,
            }
        )
    return LLMResponse(content=content, stop_reason="tool_use")
