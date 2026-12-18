"""Caption, title and end-card pictures (transparent PNGs), drawn with the app's fonts.

ffmpeg builds often lack text filters (drawtext, libass), so text is drawn here and
overlaid by ffmpeg, which works with any build.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from churchclips.vertical import fonts
from churchclips.vertical.framing import OUT_H, OUT_W
from churchclips.vertical.looks import CLASSIC, Look, contrast_between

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


def _rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    return (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16), alpha)


def _mix(a: str, b: str, share: float) -> tuple[int, int, int, int]:
    """``share`` of colour a over colour b, opaque."""
    ra, rb = _rgba(a), _rgba(b)
    return (*(round(x * share + y * (1 - share)) for x, y in zip(ra[:3], rb[:3], strict=True)), 255)  # type: ignore[return-value]


def _shown(words: tuple[str, ...], look: Look) -> list[str]:
    """The words as drawn: in capitals when the look asks, otherwise as they are."""
    return [w.upper() for w in words] if look.caps else list(words)


def _centre(size: tuple[int, int], look: Look) -> int:
    """Where the caption's middle goes. In tall shapes it keeps out of the top and bottom,
    where Shorts and Reels draw their buttons and text."""
    width, height = size
    low, high = (0.45, 0.80) if height >= width * 1.2 else (0.15, 0.90)
    return int(height * min(high, max(low, look.position)))


def _caption_font(size: tuple[int, int], look: Look) -> ImageFont.FreeTypeFont:
    return fonts.load(look.font, _px(CAPTION_SIZE * look.size / 100, size), look.weight)


def _layout(
    words: tuple[str, ...], size: tuple[int, int], look: Look
) -> tuple[list[tuple[int, float, float]], list[list[int]], ImageFont.FreeTypeFont, int]:
    width, _ = size
    f = _caption_font(size, look)
    draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    shown = _shown(words, look)
    lines = _wrap(draw, shown, f, width - 2 * _px(MARGIN, size))
    space = draw.textlength(" ", font=f)
    line_h = int(f.size * 1.18)
    top = _centre(size, look) - (len(lines) * line_h) // 2
    placed = []
    for n, line in enumerate(lines):
        widths = [draw.textlength(shown[i], font=f) for i in line]
        x = (width - (sum(widths) + space * (len(line) - 1))) / 2
        y = top + n * line_h
        for i, w in zip(line, widths, strict=True):
            placed.append((i, x, y))
            x += w + space
    return placed, lines, f, line_h


def placed(
    words: tuple[str, ...], active: int, size: tuple[int, int] = SIZE, look: Look = CLASSIC
) -> list[tuple[int, float, float]]:
    """Where each word of a caption goes: the same whichever word is being spoken, so the
    words never move as the highlight passes along."""
    del active  # the place of each word doesn't depend on it
    return _layout(words, size, look)[0]


def caption_lines(
    words: tuple[str, ...], size: tuple[int, int] = SIZE, look: Look = CLASSIC
) -> int:
    return len(_layout(words, size, look)[1])


def caption(
    words: tuple[str, ...], active: int, size: tuple[int, int] = SIZE, look: Look = CLASSIC
) -> Image.Image:
    """One caption picture in the look: the transcript's words, the spoken one picked out.
    Classic is bold white words with an outline and shadow, the spoken word in coral."""
    shown = _shown(words, look)
    where, lines, f, line_h = _layout(words, size, look)
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    widths = {i: draw.textlength(shown[i], font=f) for i, _, _ in where}
    if look.behind == "outline":
        shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow)
        for i, x, y in where:
            sdraw.text((x + _px(4, size), y + _px(6, size)), shown[i], font=f, fill=(0, 0, 0, 150))
        image = Image.alpha_composite(image, shadow.filter(ImageFilter.GaussianBlur(_px(6, size))))
    elif look.behind in ("box", "soft-box"):
        boxes = Image.new("RGBA", image.size, (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(boxes)
        pad = _px(18, size)
        alpha = 255 if look.behind == "box" else 170
        by_line = {n: [p for p in where if p[0] in line] for n, line in enumerate(lines)}
        for row in by_line.values():
            left = min(x for _, x, _ in row)
            right = max(x + widths[i] for i, x, _ in row)
            y = row[0][2]
            bdraw.rounded_rectangle(
                (left - pad, y - pad / 2, right + pad, y + line_h + pad / 4),
                radius=pad,
                fill=_rgba(look.edge, alpha),
            )
        image = Image.alpha_composite(image, boxes)
    draw = ImageDraw.Draw(image)
    stroke = _px(6, size) if look.behind == "outline" else 0
    for i, x, y in where:
        colour = _rgba(look.text)
        if i == active and look.highlight in ("color", "pop"):
            colour = _rgba(look.spoken)
        if i == active and look.highlight == "pill":
            pad = _px(10, size)
            draw.rounded_rectangle(
                (x - pad, y - pad / 2, x + widths[i] + pad, y + line_h - pad / 2),
                radius=pad * 2,
                fill=_rgba(look.spoken),
            )
            best = max(("#ffffff", "#111111"), key=lambda c: contrast_between(c, look.spoken))
            colour = _rgba(best)
        if i == active and look.highlight == "pop":
            big = fonts.load(look.font, round(f.size * 1.15), look.weight)
            grown = draw.textlength(shown[i], font=big) - widths[i]
            x, y = x - grown / 2, y - (big.size - f.size) * 0.8
            draw.text(
                (x, y), shown[i], font=big, fill=colour,
                stroke_width=stroke, stroke_fill=_rgba(look.edge),
            )  # fmt: skip
            continue
        draw.text(
            (x, y), shown[i], font=f, fill=colour,
            stroke_width=stroke, stroke_fill=_rgba(look.edge),
        )  # fmt: skip
    return image


def blank(size: tuple[int, int] = SIZE) -> Image.Image:
    return Image.new("RGBA", size, (0, 0, 0, 0))


def title(text: str, size: tuple[int, int] = SIZE, look: Look = CLASSIC) -> Image.Image:
    """The clip's title near the top, on a band. Classic: white on a soft dark band; other
    looks: their font, their text colour on their edge colour."""
    width = size[0]
    margin, px = _px(MARGIN, size), (lambda n: _px(n, size))
    image = blank(size)
    draw = ImageDraw.Draw(image)
    classic = look == CLASSIC
    f = font(SANS, px(62), 700) if classic else fonts.load(look.font, px(62), look.weight)
    if look.caps and not classic:
        text = text.upper()
    band_fill = (10, 12, 16, 165) if classic or look.behind == "none" else _rgba(look.edge, 200)
    text_fill = WHITE if classic else _rgba(look.text)
    words = text.split()
    lines = _wrap(draw, words, f, width - 2 * margin - px(60))
    line_h = px(78)
    height = len(lines) * line_h + px(50)
    top = px(170)
    band = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(band).rounded_rectangle(
        (margin, top, width - margin, top + height), radius=px(28), fill=band_fill
    )
    image = Image.alpha_composite(image, band)
    draw = ImageDraw.Draw(image)
    for n, line in enumerate(lines):
        text_line = " ".join(words[i] for i in line)
        w = draw.textlength(text_line, font=f)
        draw.text(((width - w) / 2, top + px(25) + n * line_h), text_line, font=f, fill=text_fill)
    return image


def end_card(
    line1: str, line2: str, size: tuple[int, int] = SIZE, look: Look = CLASSIC
) -> Image.Image:
    """The closing card: a heading and the church or channel below it. Classic: Fraunces on
    dark slate; other looks: their font and colours, on their box colour when they have one."""
    width, height = size
    margin, px = _px(MARGIN, size), (lambda n: _px(n, size))
    classic = look == CLASSIC
    boxed = look.behind in ("box", "soft-box")
    background = "#14171c" if classic or not boxed else look.edge
    image = Image.new("RGBA", size, CARD_BG if classic else _rgba(background))
    draw = ImageDraw.Draw(image)
    head = font(SERIF, px(96), 600) if classic else fonts.load(look.font, px(96), look.weight)
    heading_fill = WHITE if classic else _rgba(look.text)
    accent = ACCENT if classic else _rgba(look.spoken)
    sub_fill = SUB if classic else _mix(look.text, background, 0.72)
    words = line1.split()
    lines = _wrap(draw, words, head, width - 2 * margin)
    y = height // 2 - (len(lines) * px(115)) // 2 - (px(60) if line2 else 0)
    for line in lines:
        text = " ".join(words[i] for i in line)
        draw.text(
            ((width - draw.textlength(text, font=head)) / 2, y), text, font=head, fill=heading_fill
        )
        y += px(115)
    draw.rounded_rectangle(
        (width / 2 - px(60), y + px(20), width / 2 + px(60), y + px(28)), radius=px(4), fill=accent
    )
    if line2:
        sub = font(SANS, px(52), 600) if classic else fonts.load(look.font, px(52), 600)
        sub_words = line2.split()
        for line in _wrap(draw, sub_words, sub, width - 2 * margin):
            text = " ".join(sub_words[i] for i in line)
            y += px(70)
            draw.text(
                ((width - draw.textlength(text, font=sub)) / 2, y + px(30)),
                text,
                font=sub,
                fill=sub_fill,
            )
    return image
