"""The markdown report of an eval run: found@k, misses and surprises, for a person to read.

Reports quote the transcript, so they are written under the data folder, never the repo.
"""

from __future__ import annotations

from collections.abc import Sequence

from churchclips.eval.runner import EvalOutcome, SermonOutcome
from churchclips.finder import Candidate
from churchclips.segment import Sentence, format_timecode


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.0f}%"


def time_range(start: float, end: float) -> str:
    return f"{format_timecode(start)} - {format_timecode(end)} ({end - start:.1f} s)"


def text_between(sentences: Sequence[Sentence], start: float, end: float) -> str:
    """Whole sentences that overlap the time range."""
    return " ".join(s.text for s in sentences if s.end > start and s.start < end)


def _quote(text: str) -> str:
    return "> " + (" ".join(text.split()) or "(no transcript text in this range)")


def summary_rows(outcome: EvalOutcome) -> list[tuple[str, str, str, str]]:
    rows = []
    for s in outcome.scored:
        assert s.score is not None
        rows.append((s.id, str(s.score.total), str(s.score.found), percent(s.score.found_at_k)))
    rows.append(
        ("Overall", str(outcome.golden_clips), str(outcome.found), percent(outcome.found_at_k))
    )
    return rows


def _candidate(c: Candidate) -> str:
    label = f" {c.label}" if c.label else ""
    return f"{time_range(c.start, c.end)}, sentences {c.start_sentence}-{c.end_sentence}{label}"


def _sermon_section(s: SermonOutcome, k: int) -> list[str]:
    assert s.score is not None
    sc, clips = s.score, s.golden.clips
    lines = [
        f"## {s.id}",
        "",
        f"found@{k}: {sc.found} of {sc.total} ({percent(sc.found_at_k)})",
        "",
    ]
    if s.warnings:
        lines += ["Golden-file warnings:", *[f"- {w}" for w in s.warnings], ""]
    found = [i for i, m in enumerate(sc.matched_by) if m is not None]
    if found:
        lines += ["### Found", ""]
        for i in found:
            m = sc.matched_by[i]
            assert m is not None
            note = f" — {clips[i].note}" if clips[i].note else ""
            lines.append(f"- {time_range(*sc.golden[i])}{note}")
            lines.append(f"  - by {_candidate(sc.shown[m])}")
        lines.append("")
    if sc.misses:
        lines += ["### Misses", ""]
        for i in sc.misses:
            note = f" — {clips[i].note}" if clips[i].note else ""
            lines += [f"- **{time_range(*sc.golden[i])}**{note}", ""]
            lines += [_quote(text_between(s.sentences, *sc.golden[i])), ""]
    if sc.surprises:
        lines += [
            "### Surprises",
            "",
            "Shown, but not in the golden set. Some may be good clips nobody marked.",
            "",
        ]
        for i in sc.surprises:
            c = sc.shown[i]
            lines += [f"- **{_candidate(c)}**", "", _quote(c.text), ""]
    return lines


def _finder_lines(outcome: EvalOutcome) -> list[str]:
    info = outcome.settings.get("finder") or {}
    if "model" not in info:
        return []
    versions = ", ".join(f"{k} {v}" for k, v in (info.get("prompt_versions") or {}).items())
    line = f"Finder: {info.get('provider')} {info['model']}; prompts {versions}."
    usage = outcome.settings.get("usage")
    if usage:
        cost = usage.get("estimated_cost")
        line += (
            f" {usage['calls']} calls, {usage['input_tokens']} input + "
            f"{usage['cache_read_tokens']} cached + {usage['output_tokens']} output tokens; "
            + (f"estimated ${cost:.3f}." if cost is not None else "cost unknown.")
        )
    return [line, ""]


def render_report(outcome: EvalOutcome) -> str:
    k = outcome.shown
    run = f"Run {outcome.run_id}" if outcome.run_id is not None else "Unrecorded run"
    lines = [
        f"# Evaluation: {outcome.finder}",
        "",
        f"{run}, {outcome.created_at:%Y-%m-%d %H:%M} UTC. Up to {k} candidates shown per "
        f"sermon. A golden clip is found when one shown candidate covers at least "
        f"{percent(outcome.threshold)} of it.",
        "",
        *_finder_lines(outcome),
        f"| Sermon | Golden clips | Found | found@{k} |",
        "|---|---:|---:|---:|",
    ]
    for sermon, total, found, rate in summary_rows(outcome):
        name = f"**{sermon}**" if sermon == "Overall" else sermon
        lines.append(f"| {name} | {total} | {found} | {rate} |")
    lines.append("")
    skipped = [s for s in outcome.sermons if s.skipped]
    if skipped:
        lines += ["Skipped:", *[f"- {s.id}: {s.skipped}" for s in skipped], ""]
    lines += [
        "With only a few sermons, these numbers are a guide, not proof. Read the misses.",
        "",
    ]
    for s in outcome.scored:
        lines += _sermon_section(s, k)
    return "\n".join(lines).rstrip() + "\n"
