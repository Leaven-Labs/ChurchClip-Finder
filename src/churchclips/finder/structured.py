"""One model call whose answer must validate: retry once with the error, then fail."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from pydantic import BaseModel, ValidationError

from churchclips.llm import LLMError, LLMRequest, Provider, Usage, strict_schema

log = logging.getLogger(__name__)


class InvalidAnswer(LLMError):
    """The model's answer was not valid twice in a row."""


def ask[T: BaseModel](
    provider: Provider,
    request: LLMRequest,
    model: type[T],
    usage: Usage,
    check: Callable[[T], list[str]] | None = None,
    raw: list[dict[str, Any]] | None = None,
) -> T:
    """Send the request; parse and validate the answer as ``model``. ``check`` may add
    problems Pydantic can't see (such as indices past the end of the sermon)."""
    request = replace(request, schema=strict_schema(model))
    problem = ""
    for attempt in (1, 2):
        if attempt == 2:
            request = replace(
                request,
                blocks=[
                    *request.blocks,
                    f"Your previous answer could not be used: {problem}\n"
                    "Answer again, following the schema exactly.",
                ],
            )
        completion = provider.complete(request)
        usage.add(completion.usage)
        if raw is not None:
            raw.append(
                {
                    "purpose": request.purpose,
                    "attempt": attempt,
                    "model": completion.model,
                    "stop_reason": completion.stop_reason,
                    "output_tokens": completion.usage.output_tokens,
                    "reasoning_tokens": completion.usage.reasoning_tokens,
                    "seconds": round(completion.seconds, 1),
                    "text": completion.text,
                }
            )
        try:
            parsed = model.model_validate(json.loads(completion.text))
        except json.JSONDecodeError as exc:
            problem = f"it was not valid JSON ({exc.msg})"
            if completion.stop_reason in ("max_tokens", "length"):
                problem += "; it was cut off at the output limit"
        except ValidationError as exc:
            problem = f"it did not match the schema: {exc.errors()[0]['msg']} at " + ".".join(
                str(p) for p in exc.errors()[0]["loc"]
            )
        else:
            issues = check(parsed) if check else []
            if not issues:
                return parsed
            problem = "; ".join(issues[:5])
        log.warning("%s answer %d unusable: %s", request.purpose, attempt, problem)
    raise InvalidAnswer(
        f"The model's {request.purpose} answer was unusable twice ({problem}). "
        "The run was stopped; nothing from it was kept."
    )
