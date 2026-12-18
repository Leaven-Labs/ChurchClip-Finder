"""A still picture of the finished clip, drawn by the same code that makes it, so the page
shows exactly what the clip will look like."""

from __future__ import annotations

from PIL import Image

from churchclips.core.settings import VerticalSettings
from churchclips.vertical import draw
from churchclips.vertical.captions import states
from churchclips.vertical.framing import window_for
from churchclips.vertical.render import VerticalClip

WIDTH = 540
"""The preview's width; its height follows the shape."""
CAPTION_AT = 1.0
"""Seconds into the clip: the caption shown is the one on screen then (or the first)."""


def still(frame: Image.Image, clip: VerticalClip, settings: VerticalSettings) -> Image.Image:
    """The clip's window cut from a frame of the video (at the video's own size), with a
    caption and the title as they will be drawn, made ``WIDTH`` wide."""
    crop = window_for(frame.width, frame.height, clip.framing)
    size = clip.size
    picture = frame.convert("RGB").crop((crop.x, crop.y, crop.x + crop.width, crop.y + crop.height))
    picture = picture.resize(size, Image.Resampling.LANCZOS).convert("RGBA")
    if settings.captions and clip.words:
        shown = states(clip.words, clip.end - clip.start, clip.look)
        if shown:
            state = next((s for s in shown if s.start <= CAPTION_AT < s.end), shown[0])
            picture.alpha_composite(draw.caption(state.words, state.active, size, clip.look))
    if settings.title and clip.title.strip():
        picture.alpha_composite(draw.title(clip.title.strip(), size, clip.look))
    height = round(size[1] * WIDTH / size[0])
    return picture.resize((WIDTH, height), Image.Resampling.LANCZOS).convert("RGB")
