"""One ffmpeg run per share-ready clip: cut the window from the frame, scale it to the
shape's size, and overlay captions, title and end card."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from churchclips.core.settings import VerticalSettings
from churchclips.export.encoders import h264_args
from churchclips.vertical import draw
from churchclips.vertical.captions import CaptionWord, states
from churchclips.vertical.framing import Framing, out_size, window_for
from churchclips.vertical.looks import CLASSIC, Look
from churchclips.vertical.tracking import Track, sendcmd_script

FPS = 30


class VerticalError(RuntimeError):
    pass


@dataclass(frozen=True)
class VerticalClip:
    source: Path
    start: float
    end: float
    framing: Framing
    words: list[CaptionWord]
    title: str
    track: Track | None = None
    """When set, the window follows this path across, instead of holding at the framing's x."""
    follow: bool = False
    """Whether the window is to follow the speaker: the path itself is worked out from the
    video, so this, not the path, is what a file is made from."""
    look: Look = CLASSIC
    """How captions, title and end card are drawn (already in the fallback font when the
    chosen one can't show every letter)."""

    @property
    def size(self) -> tuple[int, int]:
        return out_size(self.framing.shape)


def fingerprint(clip: VerticalClip, settings: VerticalSettings) -> str:
    """A short mark of everything that shapes the finished file, so the page can tell when a
    file made earlier is out of date."""
    made_from = {
        "source": str(clip.source),
        "times": [round(clip.start, 3), round(clip.end, 3)],
        "framing": clip.framing.to_json(),
        "words": [[w.text, round(w.start, 3), round(w.end, 3)] for w in clip.words],
        "title": clip.title,
        "follow": clip.follow,
        "look": clip.look.model_dump(mode="json"),
        "settings": settings.model_dump(mode="json"),
    }
    text = json.dumps(made_from, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def probe_size(ffprobe: Path, video: Path) -> tuple[int, int]:
    """The picture's size as it is shown. A phone stores upright video as a wide picture
    marked to be turned a quarter; ffmpeg turns it when decoding, so the sizes swap."""
    result = subprocess.run(
        [
            str(ffprobe), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height:stream_tags=rotate:stream_side_data=rotation",
            "-of", "json", str(video),
        ],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    try:
        stream = json.loads(result.stdout)["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise VerticalError(f"Could not read the video size of {video.name}.") from None
    turns = [d.get("rotation") for d in stream.get("side_data_list") or [] if isinstance(d, dict)]
    turns.append((stream.get("tags") or {}).get("rotate"))
    for turn in turns:
        try:
            if turn is not None and round(float(turn)) % 180 == 90:
                return height, width
        except (TypeError, ValueError):
            continue
    return width, height


def caption_track(
    words: list[CaptionWord],
    seconds: float,
    folder: Path,
    size: tuple[int, int] = draw.SIZE,
    look: Look = CLASSIC,
) -> Path:
    """The caption pictures as an ffconcat list: each picture with how long it shows,
    and a blank picture wherever nobody is speaking."""
    blank = folder / "blank.png"
    draw.blank(size).save(blank)
    lines = ["ffconcat version 1.0"]
    t = 0.0
    last = blank
    for n, state in enumerate(states(words, seconds, look)):
        if state.start > t + 1e-3:
            lines += [f"file '{blank.name}'", f"duration {state.start - t:.3f}"]
        picture = folder / f"cap{n:04d}.png"
        draw.caption(state.words, state.active, size, look).save(picture)
        lines += [f"file '{picture.name}'", f"duration {state.end - state.start:.3f}"]
        t, last = state.end, picture
    if seconds > t + 1e-3:
        lines += [f"file '{blank.name}'", f"duration {seconds - t:.3f}"]
        last = blank
    lines.append(f"file '{last.name}'")  # ffconcat: the last entry's duration needs this
    track = folder / "captions.ffconcat"
    track.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return track


DRAFT_WIDTH = 540


def build_command(
    ffmpeg: Path,
    clip: VerticalClip,
    size: tuple[int, int],
    settings: VerticalSettings,
    folder: Path,
    dest: Path,
    draft: bool = False,
) -> list[str]:
    """The ffmpeg command for the clip. A draft is the same clip, made smaller and faster to
    look at before making the real one."""
    seconds = clip.end - clip.start
    card = settings.end_card_seconds if settings.end_card else 0.0
    total = seconds + card
    framing = clip.framing
    if clip.track is not None:  # the window starts where the path starts
        framing = Framing(framing.shape, framing.zoom, clip.track.at(0), framing.y)
    crop = window_for(size[0], size[1], framing)
    out_w, out_h = clip.size
    inputs = ["-ss", f"{clip.start:.3f}", "-t", f"{seconds:.3f}", "-i", str(clip.source)]
    moving = ""
    if clip.track is not None:
        # One crop position per source frame. The file sits in ffmpeg's working folder
        # (the temporary folder) so its name needs no escaping in the filter graph.
        script = sendcmd_script(clip.track, size[0], crop.width, seconds, 60, "crop@follow")
        (folder / "follow.cmd").write_text(script, encoding="utf-8")
        moving = "sendcmd=f=follow.cmd,crop@follow="
    graph = [
        f"[0:v]{moving or 'crop='}{crop.filter().removeprefix('crop=')},"
        f"scale={out_w}:{out_h}:flags=lanczos,fps={FPS},setsar=1"
        + (f",tpad=stop_mode=clone:stop_duration={card:.3f}" if card else "")
        + "[v0]"
    ]
    label, n = "v0", 1
    if settings.captions and clip.words:
        track = caption_track(clip.words, seconds, folder, clip.size, clip.look)
        inputs += ["-f", "concat", "-safe", "0", "-i", str(track)]
        graph.append(f"[{n}:v]format=rgba,fps={FPS}[cap]")
        graph.append(f"[{label}][cap]overlay=0:0:eof_action=pass[v{n}]")
        label, n = f"v{n}", n + 1
    if settings.title and clip.title.strip():
        picture = folder / "title.png"
        draw.title(clip.title.strip(), clip.size, clip.look).save(picture)
        inputs += ["-loop", "1", "-t", f"{total:.3f}", "-i", str(picture)]
        shown = min(settings.title_seconds, seconds)
        graph.append(f"[{label}][{n}:v]overlay=0:0:enable='lt(t,{shown:.3f})'[v{n}]")
        label, n = f"v{n}", n + 1
    if card:
        picture = folder / "end.png"
        draw.end_card(settings.end_card_line1, settings.end_card_line2, clip.size, clip.look).save(
            picture
        )
        inputs += ["-loop", "1", "-t", f"{total:.3f}", "-i", str(picture)]
        graph.append(f"[{label}][{n}:v]overlay=0:0:enable='gte(t,{seconds:.3f})'[v{n}]")
        label, n = f"v{n}", n + 1
    audio = []
    if settings.normalize_loudness:
        audio.append("loudnorm=I=-14:TP=-1:LRA=11")
    if card:
        audio += [f"afade=t=out:st={max(0.0, seconds - 0.4):.3f}:d=0.4", f"apad=pad_dur={card:.3f}"]
    graph.append("[0:a]" + (",".join(audio) or "anull") + "[a]")
    video = h264_args(ffmpeg, crf=20, bitrate="10M")
    if draft:
        graph.append(f"[{label}]scale={DRAFT_WIDTH}:-2:flags=bilinear,setsar=1[small]")
        label = "small"
        video = h264_args(ffmpeg, crf=28, bitrate="2M", fast=True)
    return [
        str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        *inputs,
        "-filter_complex", ";".join(graph),
        "-map", f"[{label}]", "-map", "[a]",
        "-t", f"{total:.3f}",
        *video,
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart",
        str(dest),
    ]  # fmt: skip


def render_vertical(
    ffmpeg: Path,
    ffprobe: Path,
    clip: VerticalClip,
    settings: VerticalSettings,
    dest: Path,
    draft: bool = False,
) -> Path:
    if clip.end <= clip.start:
        raise VerticalError("The clip has no length.")
    size = probe_size(ffprobe, clip.source)
    dest.parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="churchclips-vertical-"))
    tmp = dest.with_name(dest.stem + ".partial.mp4")
    try:
        cmd = build_command(ffmpeg, clip, size, settings, folder, tmp, draft)
        result = subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=folder)
        if result.returncode != 0:
            tmp.unlink(missing_ok=True)
            detail = (result.stderr.strip().splitlines() or ["no error output"])[-1]
            raise VerticalError(f"ffmpeg could not make {dest.name}: {detail}")
        tmp.replace(dest)
        return dest
    finally:
        shutil.rmtree(folder, ignore_errors=True)
