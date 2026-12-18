"""Caption, title and end-card pictures (transparent PNGs), drawn with the app's fonts.

ffmpeg builds often lack text filters (drawtext, libass), so text is drawn here and
overlaid by ffmpeg, which works with any build.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from churchclips.vertical.framing import OUT_H, OUT_W

FONTS = Path(__file__).parents[1] / "web" / "static" / "fonts"
SANS = FONTS / "instrument-sans-latin-wght-normal.woff2"
SERIF = FONTS / "fraunces-latin-opsz-normal.woff2"

WHITE = (255, 255, 255, 255)
ACCENT = (240, 138, 93, 255)  # the app's coral, as used in dark mode
OUTLINE = (12, 14, 18, 255)
CARD_BG = (20, 23, 28, 255)
SUB = (180, 188, 200, 255)

CAPTION_SIZE = 84
CAPTION_Y = int(OUT_H * 0.70)
MARGIN = 70
SIZE = (OUT_W, OUT_H)
"""The finished clip's size; every number below is for this size and scales with the
shorter side, so 9:16 draws exactly as before."""


def _k(size: tuple[int, int]) -> float:
    return min(size) / 1080


def _px(n: float, size: tuple[int, int]) -> int:
    return round(n * _k(size))


@cache
def font(path: Path, size: int, weight: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(path), size)
    axes = f.get_variation_axes()
    values = []
    for axis in axes:
        name = axis["name"].decode() if isinstance(axis["name"], bytes) else axis["name"]
        if name == "Weight":
            values.append(weight)
        elif name == "Optical Size":
            values.append(min(axis["maximum"], max(axis["minimum"], size)))
        else:
            values.append(axis.get("default", axis["minimum"]))
    if values:
        f.set_variation_by_axes(values)
    return f


def _wrap(
    draw: ImageDraw.ImageDraw, words: list[str], f: ImageFont.FreeTypeFont, width: int
) -> list[list[int]]:
    """Word indices per line so that each line fits ``width``."""
    lines: list[list[int]] = [[]]
    for i, _ in enumerate(words):
        trial = [*lines[-1], i]
        text = " ".join(words[j] for j in trial)
        if lines[-1] and draw.textlength(text, font=f) > width:
            lines.append([i])
        else:
            lines[-1] = trial
    return lines


def caption(words: tuple[str, ...], active: int, size: tuple[int, int] = SIZE) -> Image.Image:
    """One caption picture: bold words with an outline and shadow, the spoken word in
    the accent color, centered in the lower-middle of the frame."""
    width, height = size
    text_size, margin = _px(CAPTION_SIZE, size), _px(MARGIN, size)
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    f = font(SANS, text_size, 700)
    lines = _wrap(draw, list(words), f, width - 2 * margin)
    space = draw.textlength(" ", font=f)
    line_h = int(text_size * 1.18)
    top = int(height * 0.70) - (len(lines) * line_h) // 2
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    placed = []
    for n, line in enumerate(lines):
        widths = [draw.textlength(words[i], font=f) for i in line]
        x = (width - (sum(widths) + space * (len(line) - 1))) / 2
        y = top + n * line_h
        for i, w in zip(line, widths, strict=True):
            placed.append((i, x, y))
            sdraw.text((x + _px(4, size), y + _px(6, size)), words[i], font=f, fill=(0, 0, 0, 150))
            x += w + space
    image = Image.alpha_composite(image, shadow.filter(ImageFilter.GaussianBlur(_px(6, size))))
    draw = ImageDraw.Draw(image)
    for i, x, y in placed:
        draw.text(
            (x, y), words[i], font=f, fill=ACCENT if i == active else WHITE,
            stroke_width=_px(6, size), stroke_fill=OUTLINE,
        )  # fmt: skip
    return image


def blank(size: tuple[int, int] = SIZE) -> Image.Image:
    return Image.new("RGBA", size, (0, 0, 0, 0))


def title(text: str, size: tuple[int, int] = SIZE) -> Image.Image:
    """The clip's title near the top, on a soft dark band."""
    width = size[0]
    margin, px = _px(MARGIN, size), (lambda n: _px(n, size))
    image = blank(size)
    draw = ImageDraw.Draw(image)
    f = font(SANS, px(62), 700)
    words = text.split()
    lines = _wrap(draw, words, f, width - 2 * margin - px(60))
    line_h = px(78)
    height = len(lines) * line_h + px(50)
    top = px(170)
    band = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(band).rounded_rectangle(
        (margin, top, width - margin, top + height), radius=px(28), fill=(10, 12, 16, 165)
    )
    image = Image.alpha_composite(image, band)
    draw = ImageDraw.Draw(image)
    for n, line in enumerate(lines):
        text_line = " ".join(words[i] for i in line)
        w = draw.textlength(text_line, font=f)
        draw.text(((width - w) / 2, top + px(25) + n * line_h), text_line, font=f, fill=WHITE)
    return image


def end_card(line1: str, line2: str, size: tuple[int, int] = SIZE) -> Image.Image:
    """The closing card: a heading in Fraunces and the church or channel below it."""
    width, height = size
    margin, px = _px(MARGIN, size), (lambda n: _px(n, size))
    image = Image.new("RGBA", size, CARD_BG)
    draw = ImageDraw.Draw(image)
    head = font(SERIF, px(96), 600)
    words = line1.split()
    lines = _wrap(draw, words, head, width - 2 * margin)
    y = height // 2 - (len(lines) * px(115)) // 2 - (px(60) if line2 else 0)
    for line in lines:
        text = " ".join(words[i] for i in line)
        draw.text(((width - draw.textlength(text, font=head)) / 2, y), text, font=head, fill=WHITE)
        y += px(115)
    draw.rounded_rectangle(
        (width / 2 - px(60), y + px(20), width / 2 + px(60), y + px(28)), radius=px(4), fill=ACCENT
    )
    if line2:
        sub = font(SANS, px(52), 600)
        sub_words = line2.split()
        for line in _wrap(draw, sub_words, sub, width - 2 * margin):
            text = " ".join(sub_words[i] for i in line)
            y += px(70)
            draw.text(
                ((width - draw.textlength(text, font=sub)) / 2, y + px(30)),
                text,
                font=sub,
                fill=SUB,
            )
    return image
