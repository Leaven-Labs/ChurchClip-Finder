"""Claude through the Anthropic API.

Credentials are the SDK's own: the ``ANTHROPIC_API_KEY`` environment variable, or else
the Console sign-in made with ``ant auth login``. The app never reads, stores or logs
either.
"""

from __future__ import annotations

import time
from typing import Any

from churchclips.core.settings import AnthropicSettings
from churchclips.llm.base import Completion, LLMError, LLMRequest, Usage

FALLBACK_BETA = "server-side-fallback-2026-07-01"

NOT_SIGNED_IN = (
    "No Claude credentials found. Sign in with `ant auth login` (install it with "
    "`brew install anthropics/tap/ant`), or set ANTHROPIC_API_KEY."
)


def _plain(exc: Exception, model: str) -> LLMError:
    """Turn an SDK error into a message a church media volunteer can act on."""
    import anthropic

    text = str(getattr(exc, "message", "") or exc)
    if isinstance(exc, anthropic.AuthenticationError):
        return LLMError("Claude didn't accept the sign-in or key. Run `ant auth login` again.")
    if isinstance(exc, anthropic.PermissionDeniedError):
        return LLMError(f"This Claude account isn't allowed to use {model}.")
    if isinstance(exc, anthropic.NotFoundError):
        return LLMError(f"The Claude API doesn't know the model {model}.")
    if isinstance(exc, anthropic.RateLimitError):
        return LLMError("The Claude API is busy (rate limited). Try again in a minute.")
    if isinstance(exc, anthropic.APIStatusError):
        if "credit balance" in text.lower():
            return LLMError(
                "The Claude Console organization has no API credits. Add credits under "
                "Billing at platform.claude.com (a Max, Ultra or Team plan's monthly API "
                "credits can be claimed there)."
            )
        return LLMError(f"The Claude API answered with an error ({exc.status_code}): {text}")
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMError("The Claude API couldn't be reached. Check the internet connection.")
    if isinstance(exc, anthropic.CredentialsError) or "authentication method" in text.lower():
        return LLMError(NOT_SIGNED_IN)
    if isinstance(exc, TypeError):
        raise exc  # a programming error, not a missing sign-in
    return LLMError(f"Claude API error: {text}")


class Claude:
    name = "anthropic"

    def __init__(self, settings: AnthropicSettings, model: str | None = None, client: Any = None):
        self.settings = settings
        self.model = model or settings.model
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import anthropic

            try:
                self._client = anthropic.Anthropic(timeout=900.0, max_retries=2)
            except Exception as exc:  # no credential at all
                raise _plain(exc, self.model) from None
        return self._client

    def request_kwargs(self, request: LLMRequest) -> dict[str, Any]:
        s = self.settings
        content = []
        for i, block in enumerate(request.blocks):
            item: dict[str, Any] = {"type": "text", "text": block}
            if i == 0 and request.cache_first_block:
                item["cache_control"] = {"type": "ephemeral"}
            content.append(item)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": s.max_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": content}],
            "output_config": {
                "effort": s.coldread_effort if request.light else s.effort,
                "format": {"type": "json_schema", "schema": request.schema},
            },
        }
        if s.refusal_fallback:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs

    def complete(self, request: LLMRequest) -> Completion:
        import anthropic

        started = time.perf_counter()
        try:
            # Streaming keeps long answers (large max_tokens) clear of HTTP timeouts.
            with self.client.beta.messages.stream(**self.request_kwargs(request)) as stream:
                message = stream.get_final_message()
        except (anthropic.AnthropicError, TypeError) as exc:
            # The SDK raises TypeError when it finds no key and no sign-in.
            raise _plain(exc, self.model) from None
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            category = getattr(details, "category", None) or "unspecified"
            raise LLMError(f"Claude declined the {request.purpose} request ({category}).")
        usage = message.usage
        return Completion(
            text="".join(b.text for b in message.content if b.type == "text"),
            model=message.model,
            stop_reason=message.stop_reason,
            usage=Usage(
                input_tokens=usage.input_tokens or 0,
                output_tokens=usage.output_tokens or 0,
                cache_read_tokens=usage.cache_read_input_tokens or 0,
                cache_write_tokens=usage.cache_creation_input_tokens or 0,
                calls=1,
            ),
            seconds=time.perf_counter() - started,
        )

    def check(self) -> str:
        import anthropic

        try:
            models = [m.id for m in self.client.models.list(limit=100)]
        except (anthropic.AnthropicError, TypeError) as exc:
            raise _plain(exc, self.model) from None
        if self.model not in models:
            raise LLMError(f"Signed in, but this account can't use {self.model}.")
        return f"Claude API: signed in; {self.model} is available."
