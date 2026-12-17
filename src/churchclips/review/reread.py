"""A cold read a person asks for, of a clip they made or nudged.

It is advice. The finder's own scores, gist and reason for leaving a clip out are never
changed, so the story's counts stay true. The model reads only the clip's own text, as in
the finder (CLAUDE.md rule 3), and the words come from the transcript (rule 2).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow
from churchclips.core.settings import PROMPT_NAMES, Settings
from churchclips.finder.clip_check import cold_read, consistency
from churchclips.finder.prompts import load_prompt
from churchclips.llm import Provider, Usage
from churchclips.review.service import (
    ReviewError,
    _proposal,
    current_range,
    editing,
    sermon_map_of,
)
from churchclips.segment import Sentence

CHANGED = "The clip changed while it was being read. Get another cold read."
NOT_FOR_THIS = "A cold read is for a clip you made or moved. The finder has read this one."


def can_reread(c: CandidateRow) -> bool:
    """A clip a person made, or one whose range a person changed, that has its times. The
    one rule for the button and for the route."""
    return (c.made_by == "person" or c.edited_start_index is not None) and c.start_time is not None


def reread_of(c: CandidateRow) -> dict[str, Any] | None:
    """The stored cold read, only while it is of the clip's current range."""
    stored = c.reread
    if not stored or tuple(stored.get("range") or ()) != current_range(c):
        return None
    return stored


def prompts_for(settings: Settings) -> dict[str, str]:
    """The prompt versions in Settings, loaded as the finder loads them."""
    return {n: load_prompt(n, settings.finder.prompt_versions[n]) for n in PROMPT_NAMES}


def reread(
    session: Session,
    candidate_id: int,
    provider: Provider,
    prompts: dict[str, str],
    sentences: Sequence[Sentence],
) -> bool:
    """Read the clip as a first-time listener and check that it fits the sermon, then keep
    the result with the range it was made for. False when the clip's range changed while
    the model was answering: the read is still kept, but with its own range, so it shows
    only if the clip comes back to that range. The model is called with no lock held."""
    with editing(session, candidate_id) as c:  # a fresh read, under the lock
        if not can_reread(c):
            raise ReviewError(NOT_FOR_THIS)
        start, end = current_range(c)
        if not 0 <= start <= end < len(sentences):
            raise ReviewError("This clip's sentence range is not in the transcript.")
        proposal = _proposal(c)
        sermon_map = sermon_map_of(c.run)
    text = " ".join(s.text for s in sentences[start : end + 1])

    usage = Usage()
    raw: list[dict[str, Any]] = []
    read = cold_read(provider, prompts, text, usage, raw)
    fits = consistency(provider, prompts, read.gist, sermon_map, proposal, sentences, usage, raw)

    with editing(session, candidate_id) as c:
        changed = current_range(c) != (start, end)
        if changed and reread_of(c) is not None:
            return False  # the clip has a read for its words now; this one would replace it
        c.reread = {
            "range": [start, end],
            "provider": provider.name,
            "model": provider.model,
            "gist": read.gist,
            "standalone": read.standalone,
            "hook": read.hook,
            "payoff": read.payoff,
            "misread_risk": read.misread_risk,
            "misread_reason": read.reason,
            "consistent": fits.consistent,
            "consistency_reason": fits.reason,
        }
    return not changed
