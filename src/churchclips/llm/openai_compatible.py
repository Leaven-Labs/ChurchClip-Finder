"""A local model behind an OpenAI-compatible server (LM Studio, Ollama, llama.cpp's
llama-server), on this computer or the church network. Plain HTTP; nothing leaves the
building."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from churchclips.core.settings import OpenAICompatibleSettings
from churchclips.llm.base import Completion, LLMError, LLMRequest, Usage


class Local:
    name = "openai_compatible"

    def __init__(
        self,
        settings: OpenAICompatibleSettings,
        model: str | None = None,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        self.settings = settings
        self.url = settings.base_url.rstrip("/")
        self.model = model or settings.model
        self._open = opener
        if not self.model:
            raise LLMError(
                "No local model named. Set llm.openai_compatible.model in the config "
                "or pass --model (the name LM Studio shows for the loaded model)."
            )

    def _call(self, path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{self.url}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"},
            method="POST" if body is not None else "GET",
        )
        try:
            with self._open(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300] if exc.fp else ""
            if "context" in detail.lower() and (
                "length" in detail.lower() or "exceed" in detail.lower()
            ):
                raise LLMError(
                    "The local model's context is too small for this sermon plus "
                    f"max_tokens ({self.settings.max_tokens}). In LM Studio, load the model "
                    "with a larger context length (80k or more), or lower "
                    f"llm.openai_compatible.max_tokens. Server said: {detail}"
                ) from None
            raise LLMError(f"The local model server answered {exc.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMError(
                f"The local model server at {self.url} couldn't be reached ({exc}). "
                "Is LM Studio's server running?"
            ) from None
        except ValueError as exc:
            raise LLMError(
                f"The local model server sent something that isn't JSON: {exc}"
            ) from None

    def complete(self, request: LLMRequest) -> Completion:
        body = {
            "model": self.model,
            "max_tokens": self.settings.max_tokens,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": "\n\n".join(request.blocks)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": request.purpose, "strict": True, "schema": request.schema},
            },
        }
        started = time.perf_counter()
        data = self._call("/chat/completions", body, self.settings.timeout_seconds)
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise LLMError("The local model's answer had no message in it.") from None
        usage = data.get("usage") or {}
        details = usage.get("completion_tokens_details") or {}
        return Completion(
            text=text,
            model=data.get("model") or self.model,
            stop_reason=choice.get("finish_reason"),
            usage=Usage(
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                reasoning_tokens=int(details.get("reasoning_tokens") or 0),
                calls=1,
            ),
            seconds=time.perf_counter() - started,
        )

    def check(self) -> str:
        data = self._call("/models", None, 15)
        names = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
        if self.model not in names:
            listed = ", ".join(n for n in names if n) or "none"
            raise LLMError(f"{self.url} doesn't offer {self.model}. It offers: {listed}.")
        return f"Local model server {self.url}: {self.model} is available."
