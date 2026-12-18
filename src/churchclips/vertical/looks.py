"""Looks: every choice about how captions, titles and end cards are drawn.

A look changes how the transcript's words are drawn, never which words (CLAUDE.md rule 1):
"ALL CAPS" is drawing only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

from churchclips.vertical import fonts

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class Look(BaseModel):
    """Every field's default is Classic, the look of 0.0.1. Values out of range are kept in
    range, and anything unknown is left at its default, so a stored look always draws."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    font: str = "instrument-sans"
    weight: int = 700
    size: int = 100
    """Per cent of Classic's text size, 60 to 160."""
    text: str = "#ffffff"
    spoken: str = "#f08a5d"
    """The word being spoken."""
    edge: str = "#0c0e12"
    """The outline, or the box's colour."""
    behind: Literal["outline", "box", "soft-box", "none"] = "outline"
    highlight: Literal["color", "pill", "pop", "none"] = "color"
    words: int = 4
    """Words at a time, 1 to 4."""
    position: float = 0.70
    """The caption's centre, as a share of the height (kept where platforms draw nothing)."""
    caps: bool = False

    @field_validator("*", mode="wrap")
    @classmethod
    def _keep_in_range(cls, value: Any, handler: Any, info: Any) -> Any:
        default = cls.model_fields[info.field_name].default
        try:
            value = handler(value)
        except ValueError:
            return default
        name = info.field_name
        if name in ("text", "spoken", "edge"):
            return value.lower() if COLOR.match(value) else default
        if name == "size":
            return min(160, max(60, value))
        if name == "words":
            return min(4, max(1, value))
        if name == "weight":
            return min(900, max(100, value))
        if name == "position":
            return min(0.9, max(0.1, value))
        if name == "font":
            return value if (value in fonts.BUNDLED or value.startswith(fonts.OWN)) else default
        return value

    def tweaked(self, changes: dict[str, Any]) -> Look:
        """This look with some choices changed, kept in range."""
        return Look.model_validate({**self.model_dump(), **changes})


CLASSIC = Look()

BUILT_IN: dict[str, Look] = {
    "classic": CLASSIC,
    "bold": Look(font="anton", weight=400, size=120, spoken="#ffd23f"),
    "clean": Look(font="montserrat", weight=600, behind="soft-box", highlight="none"),
    "boxed": Look(
        font="atkinson-hyperlegible-next",
        text="#111111",
        edge="#ffffff",
        spoken="#e8603c",
        behind="box",
        highlight="pill",
    ),
    "warm": Look(
        font="lora", weight=700, text="#fff4e0", spoken="#f2a65a", edge="#2a1d12", behind="soft-box"
    ),
}
NAMES = {"classic": "Classic", "bold": "Bold", "clean": "Clean", "boxed": "Boxed", "warm": "Warm"}


def look_for_words(look: Look, words: Iterable[str]) -> tuple[Look, bool]:
    """The look to draw these words in: when its font is missing, or lacks one of their
    letters, the same look in the fallback font for the whole clip. The flag says so."""
    text = " ".join(words)
    if look.caps:
        text += " " + text.upper()
    if fonts.covers(look.font, text):
        return look, False
    return look.tweaked({"font": fonts.FALLBACK, "weight": CLASSIC.weight}), True


def _luminance(color: str) -> float:
    def channel(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_between(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


MID_GREY = "#808080"
"""What text with nothing behind it is judged against: any video can be this bright."""
LOW_CONTRAST = 3.0


def contrast(look: Look) -> float:
    """How well the text stands out from what is behind it (WCAG contrast ratio, 1 to 21).
    Below 3 the page warns, and still allows it."""
    behind = MID_GREY if look.behind == "none" else look.edge
    return contrast_between(look.text, behind)
