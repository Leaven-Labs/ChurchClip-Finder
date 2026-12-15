"""Where the tall 9:16 window sits in the wide source frame."""

from __future__ import annotations

from dataclasses import dataclass

OUT_W, OUT_H = 1080, 1920


@dataclass(frozen=True)
class Crop:
    width: int
    height: int
    x: int

    def filter(self) -> str:
        return f"crop={self.width}:{self.height}:{self.x}:0"


def _even(n: float) -> int:
    return max(2, round(n / 2) * 2)


def crop_for(source_w: int, source_h: int, center: float = 0.5) -> Crop:
    """A full-height 9:16 window centered at ``center`` (0 = left, 1 = right),
    kept inside the frame."""
    center = min(1.0, max(0.0, center))
    width = min(_even(source_h * 9 / 16), source_w - source_w % 2)
    x = round(center * source_w - width / 2)
    x = max(0, min(source_w - width, x))
    return Crop(width, source_h - source_h % 2, x - x % 2)


def window_fraction(source_w: int, source_h: int) -> float:
    """The crop's width as a share of the source width (for drawing it on a preview)."""
    return crop_for(source_w, source_h).width / source_w
