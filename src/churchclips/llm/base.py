"""The language-model interface. Same shape as ChurchRadio Manager's ``crm/llm`` (a
provider class per backend, one error type with plain messages, lazy imports), so the
two can become one shared Leaven Labs package.

What a model is sent: the app's own prompts and transcript text. Never video or audio
(CLAUDE.md rule 7). What comes back is JSON that the caller validates with Pydantic
(rule 2); providers never interpret it.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel


class LLMError(Exception):
    """The model could not be reached, refused, or answered unusably. Plain message."""


@dataclass(frozen=True)
class LLMRequest:
    purpose: str
    """Which pass this is (map, candidates, coldread, consistency); used in logs and tests."""
    system: str
    blocks: list[str]
    """User-message text blocks, in order."""
    schema: dict[str, Any]
    """JSON Schema the answer must follow."""
    cache_first_block: bool = False
    """Mark the first block for prompt caching (the transcript shared by passes 1 and 2)."""
    light: bool = False
    """A short, simple call (cold read, consistency): providers may use less effort."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    calls: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens
        self.reasoning_tokens += other.reasoning_tokens
        self.calls += other.calls


@dataclass
class Completion:
    text: str
    model: str
    """The model that answered (a server-side fallback may differ from the one asked)."""
    stop_reason: str | None
    usage: Usage = field(default_factory=Usage)
    seconds: float = 0.0


class Provider(Protocol):
    name: str
    model: str

    # A provider may also have ``parallel``: how many short calls it answers fastest at the
    # same time. Without it, calls are made one at a time.

    def complete(self, request: LLMRequest) -> Completion: ...

    def check(self) -> str:
        """A cheap call that proves the provider is reachable and accepts us. Returns a
        one-line description; raises LLMError otherwise."""
        ...


# Keywords structured-output backends may not accept; Pydantic still enforces them.
_DROP = {
    "title",
    "default",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "pattern",
    "format",
}


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """A model's JSON Schema in the strict form structured outputs want: references
    inlined, every property required, no extra properties, no constraint keywords."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def clean(node: Any) -> Any:
        if isinstance(node, list):
            return [clean(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return clean(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
        # Drop constraint keywords, but never a property because of its name: a field
        # may well be called "title" or "format".
        out = {k: clean(v) for k, v in node.items() if k not in _DROP and k != "properties"}
        if "properties" in node:
            out["properties"] = {name: clean(sub) for name, sub in node["properties"].items()}
        if out.get("type") == "object":
            out["additionalProperties"] = False
            out["required"] = list(out.get("properties", {}))
        return out

    return clean(raw)
