"""Clips are checked side by side; the result must not depend on how many at a time."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from churchclips.builtin.catalog import load_catalog
from churchclips.builtin.server import BuiltinServer
from churchclips.core.settings import Settings
from churchclips.finder.llm_finder import LLMFinder
from churchclips.llm import Completion, LLMError, LLMRequest
from churchclips.llm.recorded import Recorded
from tests.finder_fixture import answers, synthetic_sentences


class ByContent:
    """Answers each check from what it was asked, after a varying wait, so clips finish out
    of order. Notes how many calls were open at once."""

    name = "recorded"
    model = "recorded-model"

    def __init__(self, parallel: int, fail_after: int | None = None) -> None:
        self.parallel = parallel
        self.inner = Recorded(answers())
        self.lock = threading.Lock()
        self.open = self.most_open = self.checks = 0
        self.fail_after = fail_after
        self.asked: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> Completion:
        if request.purpose in ("map", "candidates"):
            return self.inner.complete(request)
        with self.lock:
            self.asked.append(request)
            self.checks += 1
            if self.fail_after is not None and self.checks > self.fail_after:
                raise LLMError("the model went away")
            self.open += 1
            self.most_open = max(self.most_open, self.open)
        seed = sum(request.blocks[0].encode())
        time.sleep(0.01 + (seed % 5) / 100)
        with self.lock:
            self.open -= 1
        if request.purpose == "coldread":
            text = (
                f'{{"gist": "gist {seed}", "standalone": {seed % 5 + 1}, "hook": 3, '
                f'"payoff": 4, "misread_risk": "low", "reason": "r"}}'
            )
        else:
            text = f'{{"consistent": {"false" if seed % 4 == 0 else "true"}, "reason": "{seed}"}}'
        return Completion(text=text, model=self.model, stop_reason="stop")

    def check(self) -> str:
        return "ok"


def test_side_by_side_gives_the_same_result(settings: Settings) -> None:
    runs = []
    for parallel in (1, 4):
        provider = ByContent(parallel)
        run = LLMFinder(settings, provider).run(synthetic_sentences(), shown=8)
        assert provider.most_open == parallel
        runs.append(run)
    one, four = runs
    assert one.assessed == four.assessed
    assert one.shown == four.shown
    strip = [[{**r, "seconds": 0} for r in run.raw] for run in runs]
    assert strip[0] == strip[1]  # recorded in clip order, not finishing order


def test_cold_reads_see_only_their_own_clip(settings: Settings) -> None:
    provider = ByContent(4)
    run = LLMFinder(settings, provider).run(synthetic_sentences(), shown=8)
    sent = sorted(r.blocks[0] for r in provider.asked if r.purpose == "coldread")
    assert all(len(r.blocks) == 1 for r in provider.asked if r.purpose == "coldread")
    assert sent == sorted(f"<clip>\n{a.text}\n</clip>" for a in run.assessed if not a.rejected)


def test_one_failure_stops_the_run(settings: Settings) -> None:
    provider = ByContent(2, fail_after=3)
    finder = LLMFinder(settings, provider)
    with pytest.raises(LLMError, match="went away"):
        finder.run(synthetic_sentences(), shown=8)
    assert provider.checks <= 5  # nothing new starts after the failure
    assert finder.last_run is not None and not finder.last_run.shown


def test_progress_counts_finished_clips(settings: Settings) -> None:
    finder = LLMFinder(settings, ByContent(4))
    seen: list[tuple[str, float]] = []
    finder.progress = lambda stage, start, end, expected: seen.append((stage, start))
    finder.run(synthetic_sentences(), shown=8)
    checks = [(m, s) for m, s in seen if "3 of 3" in m]
    assert checks[0][0].endswith("0 of 7 done") and checks[-1][0].endswith("7 of 7 done")
    assert [s for _, s in checks] == sorted(s for _, s in checks)


def test_only_measured_models_check_side_by_side() -> None:
    assert {m.id: m.parallel for m in load_catalog().models} == {
        "qwen4-35b-a3b": 1,
        "gemma-4-31b": 1,
        "gemma-4-12b-qat": 4,
        "gemma-4-e4b": 8,
    }


def test_server_shares_one_context_between_slots(tmp_path: Path) -> None:
    def command(parallel: int) -> list[str]:
        return BuiltinServer(
            tmp_path / "llama-server",
            tmp_path / "m.gguf",
            "m",
            context=81920,
            gpu_layers=999,
            reasoning_budget=-1,
            parallel=parallel,
            log_path=tmp_path / "server.log",
        ).command()

    one, eight = command(1), command(8)
    assert one[one.index("--parallel") + 1] == "1" and "--kv-unified" not in one
    assert eight[eight.index("--parallel") + 1] == "8" and "--kv-unified" in eight
