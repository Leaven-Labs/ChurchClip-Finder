"""A provider for tests: replays answers and records what it was asked."""

from __future__ import annotations

from collections.abc import Iterable

from churchclips.llm.base import Completion, LLMError, LLMRequest, Usage


class Recorded:
    name = "recorded"

    def __init__(self, answers: dict[str, Iterable[str]], model: str = "recorded-model") -> None:
        """``answers`` maps a purpose (map, candidates, coldread, consistency) to the texts
        to return, in order. The last text repeats when the list runs out."""
        self.model = model
        self.answers = {k: list(v) for k, v in answers.items()}
        self.asked: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> Completion:
        self.asked.append(request)
        queue = self.answers.get(request.purpose)
        if not queue:
            raise LLMError(f"no recorded answer for {request.purpose}")
        text = queue.pop(0) if len(queue) > 1 else queue[0]
        return Completion(
            text=text,
            model=self.model,
            stop_reason="end_turn",
            usage=Usage(input_tokens=1000, output_tokens=100, calls=1),
        )

    def check(self) -> str:
        return "recorded answers"
