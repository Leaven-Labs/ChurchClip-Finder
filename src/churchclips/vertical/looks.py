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


NO_FONT_HAS_IT = (
    "No font here can show every letter in this clip's words, so some may show as boxes."
)


def look_for_words(look: Look, words: Iterable[str]) -> tuple[Look, str | None]:
    """The look to draw these words in, and a note for the page when it isn't the look's own
    font: when that font is missing or lacks one of their letters, the same look in the
    fallback font, or else in the first of the app's fonts that has every letter, for the
    whole clip."""
    text = " ".join(w for w in words if w)
    if look.caps:
        text += " " + text.upper()
    if fonts.covers(look.font, text):
        return look, None
    for key in [fonts.FALLBACK, *(k for k in fonts.BUNDLED if k != fonts.FALLBACK)]:
        found = fonts.choice(key)
        if key != look.font and found is not None and fonts.covers(key, text):
            weight = CLASSIC.weight if key == fonts.FALLBACK else found.weight
            note = (
                "The chosen font can't show every letter in this clip's words, "
                f"so it uses {found.name}."
            )
            return look.tweaked({"font": key, "weight": weight}), note
    return look.tweaked({"font": fonts.FALLBACK, "weight": CLASSIC.weight}), NO_FONT_HAS_IT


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


# --- the church's saved looks, and each clip's look --------------------------------------------

DEFAULT_GONE = "Your default look was removed; using Classic."
BASE_GONE = "The look this clip used was removed; it uses your default now."
NAME_LIMIT = 40


class LookError(ValueError):
    """A look can't be saved or changed as asked: the message says why, in plain words."""


def _row(session: Any, ref: str) -> Any:
    from churchclips.core.models import LookRow

    if not ref.startswith("saved:") or not ref.removeprefix("saved:").isdigit():
        return None
    return session.get(LookRow, int(ref.removeprefix("saved:")))


def resolve(ref: str | None, session: Any) -> Look | None:
    """The look a reference names: a built-in key, or ``saved:<id>``. None when it names a
    saved look that no longer exists, or nothing at all."""
    if ref in BUILT_IN:
        return BUILT_IN[ref]
    row = _row(session, ref or "")
    return Look.model_validate(row.style) if row is not None else None


def default_look(settings: Any, session: Any) -> tuple[Look, str | None]:
    """The church's default look, and a note when its saved look was removed."""
    found = resolve(settings.vertical.look, session)
    return (found, None) if found is not None else (CLASSIC, DEFAULT_GONE)


def look_of(c: Any, settings: Any, session: Any) -> tuple[Look, str | None]:
    """The look a clip is drawn in: its own base look (or the church's default) with its own
    tweaks, and a note when a look it relied on was removed."""
    stored = c.look if isinstance(c.look, dict) else {}
    base_ref = stored.get("base")
    tweaks = stored.get("tweaks") if isinstance(stored.get("tweaks"), dict) else {}
    note = None
    base = resolve(base_ref, session) if base_ref else None
    if base is None:
        base, default_note = default_look(settings, session)
        note = BASE_GONE if base_ref else default_note
    return (base.tweaked(tweaks) if tweaks else base), note


def _name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise LookError("Give the look a name.")
    if len(name) > NAME_LIMIT:
        raise LookError(f"A look's name can be at most {NAME_LIMIT} characters.")
    return name


def save_look(session: Any, name: str, look: Look) -> Any:
    """Keep a look under a name. A name already taken gets " 2", " 3" and so on."""
    from churchclips.core.models import LookRow

    wanted = _name(name)
    taken = {n for (n,) in session.query(LookRow.name)}
    chosen, n = wanted, 2
    while chosen in taken:
        suffix = f" {n}"
        chosen, n = wanted[: NAME_LIMIT - len(suffix)] + suffix, n + 1
    row = LookRow(name=chosen, style=look.model_dump(mode="json"))
    session.add(row)
    session.flush()
    return row


def rename_look(session: Any, look_id: int, name: str) -> Any:
    from churchclips.core.models import LookRow

    row = session.get(LookRow, look_id)
    if row is None:
        raise LookError("That look was removed.")
    wanted = _name(name)
    other = session.query(LookRow).filter(LookRow.name == wanted, LookRow.id != look_id).first()
    if other is not None:
        raise LookError("That name is taken by another look.")
    row.name = wanted
    return row


def clips_using_look(session: Any, ref: str) -> int:
    from churchclips.core.models import CandidateRow

    rows = session.query(CandidateRow.look).filter(CandidateRow.look.is_not(None))
    return sum(1 for (look,) in rows if isinstance(look, dict) and look.get("base") == ref)


def clips_using_font(session: Any, key: str) -> int:
    from churchclips.core.models import CandidateRow

    rows = session.query(CandidateRow.look).filter(CandidateRow.look.is_not(None))
    return sum(
        1
        for (look,) in rows
        if isinstance(look, dict)
        and isinstance(look.get("tweaks"), dict)
        and look["tweaks"].get("font") == key
    )
