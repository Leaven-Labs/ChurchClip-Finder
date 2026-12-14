"""What the model may answer, as Pydantic models (CLAUDE.md: validate every response).

Answers are sentence indices, labels and reasons only. Times and words always come from
the stored transcript.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal[
    "one-liner", "story", "humor", "application", "question", "reframe", "closing", "other"
]


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Range(_Answer):
    label: str = Field(description="A few words naming it.")
    start: int = Field(description="First sentence index, inclusive.")
    end: int = Field(description="Last sentence index, inclusive.")


class Setup(_Answer):
    summary: str = Field(description="The objection or wrong view, in a few words.")
    raise_start: int
    raise_end: int
    answer_start: int
    answer_end: int


class Excluded(_Answer):
    start: int
    end: int
    reason: str


class SermonMap(_Answer):
    big_idea: str
    points: list[Range]
    stories: list[Range]
    setups: list[Setup]
    excluded: list[Excluded]


class Proposal(_Answer):
    start: int = Field(description="First sentence index, inclusive.")
    end: int = Field(description="Last sentence index, inclusive.")
    kind: Kind
    idea: str = Field(description="A short label for the idea.")
    why: str = Field(description="One or two sentences on why it works on its own.")
    title: str = Field(description="A suggested title, 60 characters or fewer.")


class CandidateList(_Answer):
    candidates: list[Proposal]


class ColdRead(_Answer):
    gist: str
    standalone: int = Field(ge=1, le=5)
    hook: int = Field(ge=1, le=5)
    payoff: int = Field(ge=1, le=5)
    misread_risk: Literal["none", "low", "high"]
    reason: str


class Consistency(_Answer):
    consistent: bool
    reason: str
