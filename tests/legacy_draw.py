"""A frozen copy of draw.py as it was in 0.0.1 (commit 7e884d6), before looks.

Never change it: the Classic look is tested to draw the same pixels as this. It reads the
app's own font files, so the comparison runs with the same fonts on any machine.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from churchclips.vertical.framing import OUT_H, OUT_W

FONTS = Path(__file__).parents[1] / "src" / "churchclips" / "web" / "static" / "fonts"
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


def caption(words: tuple[str, ...], active: int) -> Image.Image:
    """One caption picture: bold words with an outline and shadow, the spoken word in
    the accent color, centered in the lower-middle of the frame."""
    image = Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    f = font(SANS, CAPTION_SIZE, 700)
    lines = _wrap(draw, list(words), f, OUT_W - 2 * MARGIN)
    space = draw.textlength(" ", font=f)
    line_h = int(CAPTION_SIZE * 1.18)
    top = CAPTION_Y - (len(lines) * line_h) // 2
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    placed = []
    for n, line in enumerate(lines):
        widths = [draw.textlength(words[i], font=f) for i in line]
        x = (OUT_W - (sum(widths) + space * (len(line) - 1))) / 2
        y = top + n * line_h
        for i, w in zip(line, widths, strict=True):
            placed.append((i, x, y))
            sdraw.text((x + 4, y + 6), words[i], font=f, fill=(0, 0, 0, 150))
            x += w + space
    image = Image.alpha_composite(image, shadow.filter(ImageFilter.GaussianBlur(6)))
    draw = ImageDraw.Draw(image)
    for i, x, y in placed:
        draw.text(
            (x, y), words[i], font=f, fill=ACCENT if i == active else WHITE,
            stroke_width=6, stroke_fill=OUTLINE,
        )  # fmt: skip
    return image


def blank() -> Image.Image:
    return Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 0))


def title(text: str) -> Image.Image:
    """The clip's title near the top, on a soft dark band."""
    image = blank()
    draw = ImageDraw.Draw(image)
    f = font(SANS, 62, 700)
    words = text.split()
    lines = _wrap(draw, words, f, OUT_W - 2 * MARGIN - 60)
    line_h = 78
    height = len(lines) * line_h + 50
    top = 170
    band = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(band).rounded_rectangle(
        (MARGIN, top, OUT_W - MARGIN, top + height), radius=28, fill=(10, 12, 16, 165)
    )
    image = Image.alpha_composite(image, band)
    draw = ImageDraw.Draw(image)
    for n, line in enumerate(lines):
        text_line = " ".join(words[i] for i in line)
        w = draw.textlength(text_line, font=f)
        draw.text(((OUT_W - w) / 2, top + 25 + n * line_h), text_line, font=f, fill=WHITE)
    return image


def end_card(line1: str, line2: str) -> Image.Image:
    """The closing card: a heading in Fraunces and the church or channel below it."""
    image = Image.new("RGBA", (OUT_W, OUT_H), CARD_BG)
    draw = ImageDraw.Draw(image)
    head = font(SERIF, 96, 600)
    words = line1.split()
    lines = _wrap(draw, words, head, OUT_W - 2 * MARGIN)
    y = OUT_H // 2 - (len(lines) * 115) // 2 - (60 if line2 else 0)
    for line in lines:
        text = " ".join(words[i] for i in line)
        draw.text(((OUT_W - draw.textlength(text, font=head)) / 2, y), text, font=head, fill=WHITE)
        y += 115
    draw.rounded_rectangle((OUT_W / 2 - 60, y + 20, OUT_W / 2 + 60, y + 28), radius=4, fill=ACCENT)
    if line2:
        sub = font(SANS, 52, 600)
        sub_words = line2.split()
        for line in _wrap(draw, sub_words, sub, OUT_W - 2 * MARGIN):
            text = " ".join(sub_words[i] for i in line)
            y += 70
            draw.text(
                ((OUT_W - draw.textlength(text, font=sub)) / 2, y + 30), text, font=sub, fill=SUB
            )
    return image
