"""Where the window cut from the sermon video sits: its shape, zoom and position."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SHAPES: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}
"""Each shape and the size of the finished clip, width by height."""
DEFAULT_SHAPE = "9:16"
OUT_W, OUT_H = SHAPES[DEFAULT_SHAPE]
MIN_ZOOM, MAX_ZOOM = 1.0, 2.0


def _clamp(value: object, low: float, high: float, default: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return min(high, max(low, number))


@dataclass(frozen=True)
class Framing:
    """A shape, a zoom (1 = the largest window of that shape that fits), and where the
    window's center is, from 0 to 1 across and down the frame."""

    shape: str = DEFAULT_SHAPE
    zoom: float = 1.0
    x: float = 0.5
    y: float = 0.5

    def to_json(self) -> dict[str, Any]:
        return {"shape": self.shape, "zoom": self.zoom, "x": self.x, "y": self.y}

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> Framing:
        """A framing from stored or sent values, kept in range; anything unknown is left at
        its default."""
        data = data if isinstance(data, dict) else {}
        shape = data.get("shape")
        return cls(
            shape=shape if shape in SHAPES else DEFAULT_SHAPE,
            zoom=_clamp(data.get("zoom"), MIN_ZOOM, MAX_ZOOM, 1.0),
            x=_clamp(data.get("x"), 0.0, 1.0, 0.5),
            y=_clamp(data.get("y"), 0.0, 1.0, 0.5),
        )


@dataclass(frozen=True)
class Crop:
    width: int
    height: int
    x: int
    y: int

    def filter(self) -> str:
        return f"crop={self.width}:{self.height}:{self.x}:{self.y}"


def _even(n: float) -> int:
    return max(2, round(n / 2) * 2)


def out_size(shape: str) -> tuple[int, int]:
    return SHAPES.get(shape, SHAPES[DEFAULT_SHAPE])


def window_size(source_w: int, source_h: int, f: Framing) -> tuple[int, int]:
    """The window's width and height: the largest of the shape that fits the frame, divided
    by the zoom. Even numbers, as the encoder needs, and never larger than the frame."""
    out_w, out_h = out_size(f.shape)
    usable_w, usable_h = source_w - source_w % 2, source_h - source_h % 2
    if source_w * out_h >= source_h * out_w:  # the frame is wider than the shape
        height, width = source_h / f.zoom, source_h * out_w / out_h / f.zoom
    else:
        width, height = source_w / f.zoom, source_w * out_h / out_w / f.zoom
    return min(_even(width), usable_w), min(_even(height), usable_h)


def _place(center: float, size: int, span: int) -> int:
    start = round(center * span - size / 2)
    start = max(0, min(span - size, start))
    return start - start % 2


def window_for(source_w: int, source_h: int, f: Framing) -> Crop:
    """The window cut from a frame of this size, centered where the framing says and kept
    inside the frame."""
    width, height = window_size(source_w, source_h, f)
    return Crop(width, height, _place(f.x, width, source_w), _place(f.y, height, source_h))


def enlargement(source_w: int, source_h: int, f: Framing) -> float:
    """How many times the window is enlarged to make the finished clip."""
    width, _ = window_size(source_w, source_h, f)
    return out_size(f.shape)[0] / width


def window_fraction(source_w: int, source_h: int, f: Framing | None = None) -> float:
    """The window's width as a share of the frame's (for drawing it on a still, and for
    following the speaker)."""
    return window_size(source_w, source_h, f or Framing())[0] / source_w
