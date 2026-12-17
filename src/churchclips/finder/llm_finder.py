"""The LLM finder (ROADMAP 4.3-4.7): sermon map -> candidates -> checks -> cold read ->
consistency -> ranking. The model points; the code cuts (CLAUDE.md rule 2)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from churchclips.core.settings import PROMPT_NAMES, Settings
from churchclips.finder.base import Candidate, candidate_from_sentences
from churchclips.finder.cutpoints import cut_points
from churchclips.finder.examples import Example, render_examples
from churchclips.finder.prompts import PromptError, fill, load_prompt
from churchclips.finder.ranking import Rankable, rank
from churchclips.finder.schemas import (
    CandidateList,
    ColdRead,
    Consistency,
    Proposal,
    SermonMap,
)
from churchclips.finder.structured import ask
from churchclips.finder.validators import flags, map_problems, rejection
from churchclips.llm import LLMRequest, Provider, Usage, estimate_cost
from churchclips.segment import Sentence

log = logging.getLogger(__name__)


def _clock(seconds: float) -> str:
    minutes, secs = divmod(seconds, 60)
    return f"{int(minutes):02d}:{secs:04.1f}"


def numbered_transcript(sentences: Sequence[Sentence]) -> str:
    """The transcript block shared by passes 1 and 2. Start times let the model judge
    length by subtraction (M0); only the indices it returns are used."""
    lines = [
        f"[{s.index}] ({_clock(s.start)}, {s.end - s.start:.1f} s) {s.text}" for s in sentences
    ]
    return "<transcript>\n" + "\n".join(lines) + "\n</transcript>"


@dataclass
class Assessed:
    """One proposed candidate and everything the checks found."""

    proposal: Proposal
    cut_start: float | None = None
    cut_end: float | None = None
    text: str = ""
    rejected: str | None = None
    flags: list[str] = field(default_factory=list)
    cold_read: ColdRead | None = None
    consistency: Consistency | None = None
    dropped: str | None = None
    """Why it survived the checks but isn't shown (cold read, duplicate, ranking)."""
    score: float | None = None
    rank: int | None = None

    @property
    def length(self) -> float | None:
        if self.cut_start is None or self.cut_end is None:
            return None
        return self.cut_end - self.cut_start


@dataclass
class FinderRun:
    provider: str
    model: str
    prompt_versions: dict[str, str]
    settings: dict[str, Any]
    usage: Usage = field(default_factory=Usage)
    answered_by: set[str] = field(default_factory=set)
    sermon_map: SermonMap | None = None
    assessed: list[Assessed] = field(default_factory=list)
    shown: list[Candidate] = field(default_factory=list)
    cost: float | None = None
    seconds: float = 0.0
    timings: dict[str, float] = field(default_factory=dict)
    """Clock seconds a person waited per finished step: map, candidates, checks, choose.
    A step that failed or never ran is missing."""
    raw: list[dict[str, Any]] = field(default_factory=list)
    """Every model answer as received, for diagnosis. Written next to the database."""


class _Tracking:
    """Wraps a provider to note which model actually answered (fallbacks may differ)."""

    def __init__(self, inner: Provider, run: FinderRun) -> None:
        self.inner, self.run = inner, run
        self.name, self.model = inner.name, inner.model

    def complete(self, request: LLMRequest):  # type: ignore[no-untyped-def]
        completion = self.inner.complete(request)
        self.run.answered_by.add(completion.model)
        return completion

    def check(self) -> str:
        return self.inner.check()


LEARNING_CANDIDATES = "v2"
"""The candidates prompt version that shows past decisions (M5)."""


class LLMFinder:
    name = "llm"

    def __init__(
        self, settings: Settings, provider: Provider, prompts: dict[str, str] | None = None
    ) -> None:
        """``prompts`` overrides some of the configured prompt versions, e.g.
        {"candidates": "v2"}."""
        self.settings = settings
        self.provider = provider
        unknown = set(prompts or {}) - set(PROMPT_NAMES)
        if unknown:
            raise PromptError(
                f"No prompt named {', '.join(sorted(unknown))}: use {', '.join(PROMPT_NAMES)}."
            )
        chosen = dict(settings.finder.prompt_versions)
        if settings.finder.learn_from_decisions:
            chosen["candidates"] = LEARNING_CANDIDATES
        chosen.update(prompts or {})  # an explicit --prompt always wins
        self.versions = {n: chosen[n] for n in PROMPT_NAMES}
        self.prompts = {n: load_prompt(n, v) for n, v in self.versions.items()}
        self.last_run: FinderRun | None = None
        self.progress: Callable[[str, float, float, float], None] | None = None
        """Told what the finder is doing (the app's progress line)."""

    def _report(self, stage: str, start: float, end: float, expected: float) -> None:
        """Tell the page what the finder is doing: the step's share of the finder's work
        (start to end, 0 to 1) and roughly how many seconds it takes on a local model."""
        if self.progress is not None:
            self.progress(stage, start, end, expected)

    def describe(self) -> dict[str, Any]:
        s = self.settings
        out: dict[str, Any] = {
            "provider": self.provider.name,
            "model": self.provider.model,
            "prompt_versions": self.versions,
            "candidates_proposed": s.finder.candidates_proposed,
            "uses_examples": self.uses_examples,
            "learn_from_decisions": s.finder.learn_from_decisions,
            "weights": {
                "standalone": s.finder.weight_standalone,
                "hook": s.finder.weight_hook,
                "payoff": s.finder.weight_payoff,
            },
        }
        if self.provider.name == "anthropic":
            out["effort"] = s.llm.anthropic.effort
            out["coldread_effort"] = s.llm.anthropic.coldread_effort
            out["refusal_fallback"] = s.llm.anthropic.refusal_fallback
        return out

    # The Finder protocol (M2 eval).
    def find(
        self, sentences: Sequence[Sentence], *, shown: int, audio_path: Path | None = None
    ) -> list[Candidate]:
        return self.run(sentences, shown=shown, audio_path=audio_path).shown

    @property
    def uses_examples(self) -> bool:
        return "{examples}" in self.prompts["candidates"]

    def run(
        self,
        sentences: Sequence[Sentence],
        *,
        shown: int,
        audio_path: Path | None = None,
        examples: list[Example] | None = None,
    ) -> FinderRun:
        started = time.perf_counter()
        run = FinderRun(
            provider=self.provider.name,
            model=self.provider.model,
            prompt_versions=dict(self.versions),
            settings=self.describe(),
        )
        self.last_run = run
        provider = _Tracking(self.provider, run)
        if [s.index for s in sentences] != list(range(len(sentences))):
            raise ValueError("sentences must be numbered 0..n-1 in order")
        audio = _load_audio(audio_path)
        clips = self.settings.clips
        transcript = numbered_transcript(sentences)
        system = self.prompts["system"]

        # Pass 1: sermon map.
        step = time.perf_counter()
        log.info("Pass 1: sermon map (%s)", self.provider.model)
        self._report("Reading the whole sermon (1 of 3)", 0.0, 0.3, 180)
        run.sermon_map = ask(
            provider,
            LLMRequest("map", system, [transcript, self.prompts["map"]], {}, True),
            SermonMap,
            run.usage,
            check=lambda m: map_problems(m, len(sentences)),
            raw=run.raw,
        )
        run.timings["map"] = time.perf_counter() - step

        # Pass 2: candidates.
        step = time.perf_counter()
        log.info("Pass 2: candidates")
        self._report("Proposing clips (2 of 3)", 0.3, 0.75, 300)
        task = fill(
            self.prompts["candidates"],
            count=self.settings.finder.candidates_proposed,
            min_seconds=f"{clips.min_seconds:g}",
            max_seconds=f"{clips.max_seconds:g}",
            target_seconds=f"{clips.target_seconds:g}",
        )
        if self.uses_examples:
            task = fill(task, examples=render_examples(examples or []))
            run.settings["examples"] = [
                {"candidate": e.candidate_id, "sermon": e.sermon_id, "decision": e.decision}
                for e in examples or []
            ]
        sermon_map_json = run.sermon_map.model_dump_json(indent=1)
        proposals = ask(
            provider,
            LLMRequest(
                "candidates",
                system,
                [transcript, f"<sermon_map>\n{sermon_map_json}\n</sermon_map>\n\n{task}"],
                {},
                True,
            ),
            CandidateList,
            run.usage,
            check=lambda c: [] if c.candidates else ["it proposed no candidates"],
            raw=run.raw,
        ).candidates
        run.timings["candidates"] = time.perf_counter() - step

        # Code checks: cut points, rejections, flags.
        step = time.perf_counter()
        for p in sorted(proposals, key=lambda p: (p.start, p.end)):
            item = Assessed(proposal=p)
            run.assessed.append(item)
            if 0 <= p.start <= p.end < len(sentences):
                item.cut_start, item.cut_end = cut_points(sentences, p.start, p.end, audio)
                item.text = " ".join(s.text for s in sentences[p.start : p.end + 1])
                item.flags = flags(p, sentences)
            item.rejected = rejection(
                p, len(sentences), run.sermon_map, item.length, clips.min_seconds, clips.max_seconds
            )

        code_checks = time.perf_counter() - step

        # Pass 3: cold read (only the clip's own text) and consistency. The whole stage is
        # timed, not each call, because the calls overlap.
        step = time.perf_counter()
        survivors = [a for a in run.assessed if a.rejected is None]
        log.info("Pass 3: cold read of %d candidates", len(survivors))
        self._check_clips(provider, run, survivors, sentences)
        run.timings["checks"] = time.perf_counter() - step

        # Ranking and variety.
        step = time.perf_counter()
        w = self.settings.finder
        rankable = []
        for key, item in enumerate(run.assessed):
            if item.rejected or item.dropped or item.cold_read is None:
                continue
            c = item.cold_read
            item.score = (
                w.weight_standalone * c.standalone
                + w.weight_hook * c.hook
                + w.weight_payoff * c.payoff
            )
            point = _main_point(run.sermon_map, item.proposal)
            group = f"point:{point.label}" if point else f"idea:{item.proposal.idea.lower()}"
            assert item.cut_start is not None and item.cut_end is not None
            rankable.append(Rankable(key, item.cut_start, item.cut_end, item.score, group))
        order, left_out = rank(rankable, shown)
        for key, reason in left_out.items():
            run.assessed[key].dropped = reason
        for position, key in enumerate(order, start=1):
            item = run.assessed[key]
            item.rank = position
            candidate = candidate_from_sentences(
                sentences, item.proposal.start, item.proposal.end, label=item.proposal.title
            )
            # Cut points widen the range slightly beyond the words; times still come
            # from the transcript, never from the model.
            run.shown.append(
                Candidate(
                    start_sentence=candidate.start_sentence,
                    end_sentence=candidate.end_sentence,
                    start=item.cut_start or candidate.start,
                    end=item.cut_end or candidate.end,
                    text=candidate.text,
                    label=candidate.label,
                )
            )

        run.timings["choose"] = code_checks + (time.perf_counter() - step)
        run.cost = estimate_cost(self.settings.llm.prices, self.provider.model, run.usage)
        run.seconds = time.perf_counter() - started
        return run

    def _check_clips(
        self,
        provider: Provider,
        run: FinderRun,
        items: Sequence[Assessed],
        sentences: Sequence[Sentence],
    ) -> None:
        """Cold read and consistency for each clip. No clip's checks depend on another
        clip, so several run at once when the provider allows it. The first failure
        stops the run."""
        if not items:
            return
        sermon_map = run.sermon_map
        assert sermon_map is not None
        # Each clip notes its own calls; they are added to the run in clip order, so the
        # record doesn't depend on which clip finished first.
        notes: list[tuple[Usage, list[dict[str, Any]]]] = [(Usage(), []) for _ in items]
        failed = threading.Event()

        def check(n: int) -> None:
            if failed.is_set():
                return
            try:
                self._check_clip(provider, sermon_map, items[n], sentences, *notes[n], failed)
            except BaseException:
                failed.set()
                raise

        def report(done: int) -> None:
            self._report(
                f"Checking each clip on its own (3 of 3): {done} of {len(items)} done",
                0.75 + 0.25 * done / len(items),
                0.75 + 0.25 * min(done + 1, len(items)) / len(items),
                30,
            )

        workers = min(getattr(self.provider, "parallel", 1), len(items))
        report(0)
        try:
            with ThreadPoolExecutor(workers, thread_name_prefix="clip-check") as pool:
                futures = [pool.submit(check, n) for n in range(len(items))]
                for done, future in enumerate(as_completed(futures), start=1):
                    future.result()
                    report(done)
        finally:
            for usage, raw in notes:
                run.usage.add(usage)
                run.raw.extend(raw)

    def _check_clip(
        self,
        provider: Provider,
        sermon_map: SermonMap,
        item: Assessed,
        sentences: Sequence[Sentence],
        usage: Usage,
        raw: list[dict[str, Any]],
        failed: threading.Event,
    ) -> None:
        # The cold read sees only the clip's own text (CLAUDE.md rule 3).
        item.cold_read = ask(
            provider,
            LLMRequest(
                "coldread",
                self.prompts["coldread"],
                [f"<clip>\n{item.text}\n</clip>"],
                {},
                light=True,
            ),
            ColdRead,
            usage,
            raw=raw,
        )
        if failed.is_set():  # another clip's check failed: the run is over
            return
        point = _main_point(sermon_map, item.proposal)
        point_text = (
            f"{point.label}: " + " ".join(s.text for s in sentences[point.start : point.end + 1])
            if point
            else "(no main point covers this part of the sermon)"
        )
        item.consistency = ask(
            provider,
            LLMRequest(
                "consistency",
                self.prompts["consistency"],
                [
                    f"<gist>\n{item.cold_read.gist}\n</gist>",
                    f"<big_idea>\n{sermon_map.big_idea}\n</big_idea>",
                    f"<point>\n{point_text}\n</point>",
                ],
                {},
                light=True,
            ),
            Consistency,
            usage,
            raw=raw,
        )
        if item.cold_read.misread_risk == "high":
            item.dropped = f"high misread risk: {item.cold_read.reason}"
        elif not item.consistency.consistent:
            item.dropped = f"inconsistent with the sermon: {item.consistency.reason}"


def _main_point(sermon_map: SermonMap, p: Proposal):  # type: ignore[no-untyped-def]
    """The map point that overlaps the candidate most, if any."""
    best, best_overlap = None, 0
    for point in sermon_map.points:
        overlap = min(p.end, point.end) - max(p.start, point.start) + 1
        if overlap > best_overlap:
            best, best_overlap = point, overlap
    return best


def _load_audio(path: Path | None) -> np.ndarray | None:
    if path is None or not path.is_file():
        return None
    from churchclips.ingest import load_wav

    try:
        return load_wav(path)
    except Exception:  # cut points fall back to the pause midpoints
        log.warning("Could not read %s; cut points use pause midpoints.", path.name)
        return None
