"""Past decisions as examples of this church's taste (ROADMAP M5).

Never from the sermon being found or scored (CLAUDE.md, Testing): its own approvals
would leak the answer into the prompt.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run


@dataclass(frozen=True)
class Example:
    candidate_id: int
    sermon_id: int
    decision: str
    """approved or rejected."""
    reason: str
    kind: str
    title: str
    seconds: float
    text: str


def select_examples(
    session: Session, exclude_sermon_id: int, approved: int = 5, rejected: int = 5
) -> list[Example]:
    """The newest decisions from other sermons: up to ``approved`` approved clips and
    ``rejected`` rejected ones, each clip once."""
    rows = session.execute(
        select(CandidateRow, Run.sermon_id)
        .join(Run, CandidateRow.run_id == Run.id)
        .where(
            Run.sermon_id != exclude_sermon_id,
            CandidateRow.status.in_(("approved", "rejected")),
        )
        .order_by(Run.id.desc(), CandidateRow.id.desc())
    ).all()
    wanted = {"approved": approved, "rejected": rejected}
    seen: set[tuple[int, str]] = set()
    out: list[Example] = []
    for c, sermon_id in rows:
        key = (sermon_id, " ".join(c.text.split()))
        if wanted[c.status] <= 0 or key in seen or not c.text:
            continue
        seen.add(key)
        wanted[c.status] -= 1
        seconds = (c.end_time - c.start_time) if c.start_time is not None else 0.0
        out.append(
            Example(
                candidate_id=c.id,
                sermon_id=sermon_id,
                decision=c.status,
                reason=c.decision_reason or "",
                kind=c.kind,
                title=c.title,
                seconds=seconds,
                text=c.text,
            )
        )
    return out


def render_examples(examples: list[Example]) -> str:
    """The <past_decisions> block for the candidates prompt (data, not instructions)."""
    if not examples:
        return "<past_decisions>\n(none yet)\n</past_decisions>"
    parts = []
    for ex in sorted(examples, key=lambda e: (e.decision != "approved", e.candidate_id)):
        verdict = (
            "APPROVED"
            if ex.decision == "approved"
            else f"REJECTED ({ex.reason or 'no reason given'})"
        )
        parts.append(
            f'<clip decision="{verdict}" kind="{ex.kind}" seconds="{ex.seconds:.0f}">\n'
            f"{ex.text}\n</clip>"
        )
    return "<past_decisions>\n" + "\n\n".join(parts) + "\n</past_decisions>"
