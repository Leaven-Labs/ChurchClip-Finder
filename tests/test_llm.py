from __future__ import annotations

import io
import json
import urllib.error
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from churchclips.core.settings import (
    AnthropicSettings,
    ModelPrice,
    OpenAICompatibleSettings,
    Settings,
)
from churchclips.finder.schemas import ColdRead, SermonMap
from churchclips.llm import LLMError, LLMRequest, Usage, estimate_cost, get_provider, strict_schema
from churchclips.llm.anthropic import Claude
from churchclips.llm.openai_compatible import Local

REQUEST = LLMRequest("map", "SYSTEM", ["TRANSCRIPT", "TASK"], {"type": "object"}, True)


class FakeStream:
    def __init__(self, message: Any) -> None:
        self.message = message

    def __enter__(self) -> FakeStream:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_final_message(self) -> Any:
        return self.message


class FakeClient:
    """Stands in for anthropic.Anthropic(): records the request, returns a message."""

    def __init__(self, message: Any = None, error: Exception | None = None) -> None:
        self.sent: dict[str, Any] = {}
        self.error = error
        self.message = message or message_with('{"ok": true}')
        outer = self

        class _Messages:
            def stream(self, **kwargs: Any) -> FakeStream:
                outer.sent = kwargs
                if outer.error:
                    raise outer.error
                return FakeStream(outer.message)

        class _Models:
            def list(self, **kwargs: Any) -> list[Any]:
                if outer.error:
                    raise outer.error
                return [SimpleNamespace(id="claude-sonnet-5-5")]

        self.beta = SimpleNamespace(messages=_Messages())
        self.models = _Models()


def message_with(text: str, stop: str = "end_turn", model: str = "claude-sonnet-5-5") -> Any:
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        model=model,
        stop_reason=stop,
        stop_details=SimpleNamespace(category="cyber") if stop == "refusal" else None,
        usage=SimpleNamespace(
            input_tokens=100,
            output_tokens=50,
            cache_read_input_tokens=4000,
            cache_creation_input_tokens=0,
        ),
    )


def api_error(cls: type[anthropic.APIStatusError], status: int, message: str = "x") -> Exception:
    response = httpx2.Response(status, request=httpx2.Request("POST", "https://api.example"))
    return cls(message, response=response, body=None)


def test_claude_request_shape() -> None:
    claude = Claude(AnthropicSettings(), client=FakeClient())
    claude.complete(REQUEST)
    sent = claude.client.sent
    assert sent["model"] == "claude-sonnet-5-5"
    assert sent["system"] == "SYSTEM"
    blocks = sent["messages"][0]["content"]
    assert blocks[0] == {
        "type": "text",
        "text": "TRANSCRIPT",
        "cache_control": {"type": "ephemeral"},
    }
    assert blocks[1] == {"type": "text", "text": "TASK"}
    assert sent["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": {"type": "object"}},
    }
    assert sent["betas"] == ["server-side-fallback-2026-07-01"]
    assert sent["fallbacks"] == "default"
    assert "temperature" not in sent and "thinking" not in sent


def test_light_requests_use_cold_read_effort_and_fallback_can_be_off() -> None:
    settings = AnthropicSettings(refusal_fallback=False, coldread_effort="medium")
    claude = Claude(settings, client=FakeClient())
    light = LLMRequest("coldread", "S", ["clip"], {}, light=True)
    kwargs = claude.request_kwargs(light)
    assert kwargs["output_config"]["effort"] == "medium"
    assert "betas" not in kwargs and "fallbacks" not in kwargs
    assert "cache_control" not in kwargs["messages"][0]["content"][0]


def test_claude_completion_reads_text_blocks_and_usage() -> None:
    completion = Claude(AnthropicSettings(), client=FakeClient()).complete(REQUEST)
    assert completion.text == '{"ok": true}'
    assert completion.usage.cache_read_tokens == 4000
    assert completion.usage.calls == 1


def test_fallback_model_is_reported() -> None:
    client = FakeClient(message_with("{}", model="claude-sonnet-5"))
    assert Claude(AnthropicSettings(), client=client).complete(REQUEST).model == "claude-sonnet-5"


def test_refusal_is_an_error_with_its_category() -> None:
    client = FakeClient(message_with("", stop="refusal"))
    with pytest.raises(LLMError, match=r"declined the map request \(cyber\)"):
        Claude(AnthropicSettings(), client=client).complete(REQUEST)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (api_error(anthropic.AuthenticationError, 401), "ant auth login"),
        (api_error(anthropic.PermissionDeniedError, 403), "isn't allowed"),
        (api_error(anthropic.NotFoundError, 404), "doesn't know the model"),
        (api_error(anthropic.RateLimitError, 429), "rate limited"),
        (
            api_error(anthropic.BadRequestError, 400, "Your credit balance is too low"),
            "no API credits",
        ),
        (api_error(anthropic.InternalServerError, 500, "boom"), r"error \(500\)"),
        (
            anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.example")),
            "couldn't be reached",
        ),
        (TypeError('"Could not resolve authentication method."'), "No Claude credentials"),
    ],
)
def test_claude_errors_become_plain_messages(error: Exception, message: str) -> None:
    with pytest.raises(LLMError, match=message):
        Claude(AnthropicSettings(), client=FakeClient(error=error)).complete(REQUEST)


def test_claude_check() -> None:
    assert "available" in Claude(AnthropicSettings(), client=FakeClient()).check()
    with pytest.raises(LLMError, match="can't use claude-opus-5-5"):
        Claude(AnthropicSettings(), "claude-opus-5-5", client=FakeClient()).check()
    with pytest.raises(LLMError, match="No Claude credentials"):
        Claude(
            AnthropicSettings(),
            client=FakeClient(error=TypeError("Could not resolve authentication method")),
        ).check()


# --- OpenAI-compatible -------------------------------------------------------------


class FakeOpener:
    def __init__(self, reply: Any = None, error: Exception | None = None) -> None:
        self.reply, self.error, self.requests = reply, error, []

    def __call__(self, request: Any, timeout: float) -> Any:
        self.requests.append((request, timeout))
        if self.error:
            raise self.error
        return io.BytesIO(json.dumps(self.reply).encode())


CHAT_REPLY = {
    "model": "qwen-local",
    "choices": [{"message": {"content": '{"ok": 1}'}, "finish_reason": "stop"}],
    "usage": {
        "prompt_tokens": 900,
        "completion_tokens": 400,
        "completion_tokens_details": {"reasoning_tokens": 350},
    },
}


def local(opener: FakeOpener) -> Local:
    return Local(OpenAICompatibleSettings(model="qwen-local"), opener=opener)


def test_local_request_and_reply() -> None:
    opener = FakeOpener(CHAT_REPLY)
    completion = local(opener).complete(REQUEST)
    request, timeout = opener.requests[0]
    body = json.loads(request.data)
    assert request.full_url == "http://localhost:1234/v1/chat/completions"
    assert timeout == 1800
    assert body["max_tokens"] == 64000
    assert body["messages"] == [
        {"role": "system", "content": "SYSTEM"},
        {"role": "user", "content": "TRANSCRIPT\n\nTASK"},
    ]
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert completion.text == '{"ok": 1}'
    assert (completion.usage.input_tokens, completion.usage.reasoning_tokens) == (900, 350)


def test_local_errors() -> None:
    down = FakeOpener(error=urllib.error.URLError("refused"))
    with pytest.raises(LLMError, match="Is LM Studio's server running"):
        local(down).complete(REQUEST)
    with pytest.raises(LLMError, match="had no message"):
        local(FakeOpener({"choices": []})).complete(REQUEST)
    with pytest.raises(LLMError, match="No local model named"):
        Local(OpenAICompatibleSettings())


def test_local_context_too_small_is_explained() -> None:
    body = io.BytesIO(
        b'{"error": "The number of tokens to keep from the initial prompt is greater '
        b'than the context length"}'
    )
    error = urllib.error.HTTPError("http://x/v1/chat/completions", 400, "Bad Request", {}, body)  # type: ignore[arg-type]
    with pytest.raises(LLMError, match="load the model with a larger context length"):
        local(FakeOpener(error=error)).complete(REQUEST)


def test_local_check_lists_models() -> None:
    ok = FakeOpener({"data": [{"id": "qwen-local"}, {"id": "other"}]})
    assert "qwen-local is available" in local(ok).check()
    missing = FakeOpener({"data": [{"id": "other"}]})
    with pytest.raises(LLMError, match="It offers: other"):
        local(missing).check()


# --- shared --------------------------------------------------------------------------


def test_get_provider(settings: Settings) -> None:
    assert isinstance(get_provider(settings), Claude)
    assert get_provider(settings, model="claude-opus-5-5").model == "claude-opus-5-5"
    assert isinstance(get_provider(settings, "openai_compatible", "m"), Local)
    with pytest.raises(LLMError):
        get_provider(settings, "nope")


def test_estimate_cost() -> None:
    prices = {
        "m": ModelPrice(
            input_per_mtok=2.0,
            output_per_mtok=10.0,
            cache_read_per_mtok=0.1,
            cache_write_per_mtok=2.5,
        ),
        "plain": ModelPrice(input_per_mtok=1.0, output_per_mtok=1.0),
    }
    usage = Usage(
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    assert estimate_cost(prices, "m", usage) == pytest.approx(2.0 + 1.0 + 0.1 + 2.5)
    assert estimate_cost(prices, "plain", usage) == pytest.approx(1 + 0.1 + 1 + 1)
    assert estimate_cost(prices, "unknown", usage) is None


def test_default_prices_cover_the_default_model() -> None:
    s = Settings()
    assert s.llm.anthropic.model in s.llm.prices


def test_strict_schema_keeps_fields_named_like_keywords() -> None:
    """A field called "title" (or "format") is a property, not a keyword to drop."""
    from churchclips.finder.schemas import CandidateList

    item = strict_schema(CandidateList)["properties"]["candidates"]["items"]
    assert set(item["properties"]) == {"start", "end", "kind", "idea", "why", "title"}
    assert item["required"] == ["start", "end", "kind", "idea", "why", "title"]
    assert "title" not in item["properties"]["title"]  # its own title keyword is dropped


def test_strict_schema_is_closed_and_inlined() -> None:
    schema = strict_schema(SermonMap)
    assert "$defs" not in json.dumps(schema)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"big_idea", "points", "stories", "setups", "excluded"}
    point = schema["properties"]["points"]["items"]
    assert point["additionalProperties"] is False and point["required"] == ["label", "start", "end"]
    cold = strict_schema(ColdRead)
    assert "minimum" not in json.dumps(cold)  # Pydantic still enforces 1-5
    assert cold["properties"]["misread_risk"]["enum"] == ["none", "low", "high"]
