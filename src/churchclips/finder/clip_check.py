"""The two checks the finder makes of a clip on its own: the cold read and the check that
its meaning fits the sermon (ROADMAP 4.6). The finder and the Get a cold read button on the
review page both use them, so the requests are the same."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from churchclips.finder.schemas import ColdRead, Consistency, Proposal, SermonMap
from churchclips.finder.structured import ask
from churchclips.llm import LLMRequest, Provider, Usage
from churchclips.segment import Sentence


def main_point(sermon_map: SermonMap, p: Proposal):  # type: ignore[no-untyped-def]
    """The map point that overlaps the candidate most, if any."""
    best, best_overlap = None, 0
    for point in sermon_map.points:
        overlap = min(p.end, point.end) - max(p.start, point.start) + 1
        if overlap > best_overlap:
            best, best_overlap = point, overlap
    return best


def cold_read(
    provider: Provider,
    prompts: dict[str, str],
    text: str,
    usage: Usage,
    raw: list[dict[str, Any]],
) -> ColdRead:
    """A first-time listener's read of the clip. The model sees only the clip's own text
    (CLAUDE.md rule 3)."""
    return ask(
        provider,
        LLMRequest(
            "coldread",
            prompts["coldread"],
            [f"<clip>\n{text}\n</clip>"],
            {},
            light=True,
        ),
        ColdRead,
        usage,
        raw=raw,
    )


def consistency(
    provider: Provider,
    prompts: dict[str, str],
    gist: str,
    sermon_map: SermonMap,
    proposal: Proposal,
    sentences: Sequence[Sentence],
    usage: Usage,
    raw: list[dict[str, Any]],
) -> Consistency:
    """Whether what the first-time listener heard fits the sermon's big idea and the main
    point the clip is part of."""
    point = main_point(sermon_map, proposal)
    point_text = (
        f"{point.label}: " + " ".join(s.text for s in sentences[point.start : point.end + 1])
        if point
        else "(no main point covers this part of the sermon)"
    )
    return ask(
        provider,
        LLMRequest(
            "consistency",
            prompts["consistency"],
            [
                f"<gist>\n{gist}\n</gist>",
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
