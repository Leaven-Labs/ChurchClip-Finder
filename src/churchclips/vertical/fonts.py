"""The fonts captions, titles and end cards can be drawn in: those that come with the app
(all under the SIL Open Font License) and any the church adds."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PIL import ImageFont

FONTS = Path(__file__).parents[1] / "web" / "static" / "fonts"
FALLBACK = "instrument-sans"
"""Drawn instead of a font that is missing, or lacks a letter a clip needs."""
OWN = "own:"
"""Keys of the church's own fonts start with this, then the start of the file's SHA-256."""


@dataclass(frozen=True)
class FontChoice:
    key: str
    name: str
    path: Path
    weight: int
    """The weight drawn when a look doesn't ask for another (variable fonts take any)."""


BUNDLED: dict[str, tuple[str, str, int]] = {
    "instrument-sans": ("Instrument Sans", "instrument-sans-latin-wght-normal.woff2", 700),
    "fraunces": ("Fraunces", "fraunces-latin-opsz-normal.woff2", 600),
    "montserrat": ("Montserrat", "montserrat-latin-wght-normal.woff2", 700),
    "anton": ("Anton", "anton-latin-400-normal.woff2", 400),
    "bebas-neue": ("Bebas Neue", "bebas-neue-latin-400-normal.woff2", 400),
    "lora": ("Lora", "lora-latin-wght-normal.woff2", 700),
    "atkinson-hyperlegible-next": (
        "Atkinson Hyperlegible Next",
        "atkinson-hyperlegible-next-latin-wght-normal.woff2",
        700,
    ),
}
"""Key: name, file in ``web/static/fonts``, usual weight. A font whose file isn't there is
not offered, and a look that names it is drawn in the fallback."""

_own_dir: Path | None = None
_lock = threading.Lock()


def use_data_dir(data_dir: Path) -> None:
    """Where the church's own fonts are kept (``<data>/fonts``)."""
    global _own_dir
    with _lock:
        _own_dir = data_dir / "fonts"


def own_dir() -> Path | None:
    return _own_dir


def _own(key: str) -> FontChoice | None:
    folder = _own_dir
    if folder is None or not key.startswith(OWN):
        return None
    prefix = key.removeprefix(OWN)
    if not prefix.isalnum():
        return None
    for path in sorted(folder.glob(f"{prefix}*")):
        if path.suffix.lower() in (".ttf", ".otf"):
            return FontChoice(key, _family(path) or path.stem, path, 700)
    return None


def _family(path: Path) -> str | None:
    try:
        name = ImageFont.truetype(str(path), 20).getname()[0]
    except OSError:
        return None
    return name or None


def choice(key: str) -> FontChoice | None:
    """The font with this key, if its file is there."""
    if key in BUNDLED:
        name, file, weight = BUNDLED[key]
        path = FONTS / file
        return FontChoice(key, name, path, weight) if path.is_file() else None
    return _own(key)


def available() -> list[FontChoice]:
    """Every font a look can use now: the app's, then the church's own."""
    out = [c for c in (choice(k) for k in BUNDLED) if c is not None]
    folder = _own_dir
    if folder is not None and folder.is_dir():
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() in (".ttf", ".otf"):
                found = _own(OWN + path.stem[:16])
                if found is not None:
                    out.append(found)
    return out


@cache
def _load(path: Path, size: int, weight: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(path), size)
    try:
        axes = f.get_variation_axes()
    except OSError:  # not a variable font
        return f
    values = []
    for axis in axes:
        name = axis["name"].decode() if isinstance(axis["name"], bytes) else axis["name"]
        if name == "Weight":
            values.append(min(axis["maximum"], max(axis["minimum"], weight)))
        elif name == "Optical Size":
            values.append(min(axis["maximum"], max(axis["minimum"], size)))
        else:
            values.append(axis.get("default", axis["minimum"]))
    if values:
        f.set_variation_by_axes(values)
    return f


def load(key: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    """The font at this size and weight, or the fallback when it can't be had."""
    found = choice(key) or choice(FALLBACK)
    assert found is not None, "the app's own fallback font is missing"
    return _load(found.path, size, weight or found.weight)


@cache
def _blank_glyph(path: Path) -> bytes:
    """What the font draws for a letter it doesn't have (from the private use area, which no
    font in a church's caption needs)."""
    f = ImageFont.truetype(str(path), 48)
    return bytes(f.getmask(""))


@cache
def _has(path: Path, letter: str) -> bool:
    f = ImageFont.truetype(str(path), 48)
    return bytes(f.getmask(letter)) != _blank_glyph(path)


def covers(key: str, text: str) -> bool:
    """Whether the font is there and has every letter of the text."""
    found = choice(key)
    if found is None:
        return False
    return all(_has(found.path, ch) for ch in set(text) if not ch.isspace())
