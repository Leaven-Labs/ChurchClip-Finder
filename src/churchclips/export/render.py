"""Frame-accurate MP4s of approved clips, cut from the original video with ffmpeg."""

from __future__ import annotations

import contextlib
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from churchclips.core.models import CandidateRow, Run, Sermon
from churchclips.export.cutlist import CSV_ENCODING, clip_filename, slug, to_csv, to_json
from churchclips.export.encoders import h264_args


class RenderError(RuntimeError):
    pass


def export_dir(data_dir: Path, sermon: Sermon, run: Run | None = None) -> Path:
    """The sermon's export folder, or that of one run (``--run`` on the command line)."""
    tail = f"run{run.id}" if run else str(sermon.id)
    return data_dir / "exports" / f"{slug(sermon.title)}-{tail}"


def render_clip(ffmpeg: Path, source: Path, start: float, end: float, dest: Path) -> Path:
    """Re-encode [start, end) of the source: seeking with re-encoding is frame-accurate,
    and the frame keeps its recorded 16:9 shape."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".partial.mp4")
    cmd = [
        str(ffmpeg),
        "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{start:.3f}",
        "-i", str(source),
        "-t", f"{end - start:.3f}",
        "-map", "0:v:0", "-map", "0:a:0?",
        *h264_args(ffmpeg, crf=18, bitrate="12M"),
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        str(tmp),
    ]  # fmt: skip
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        detail = (result.stderr.strip().splitlines() or ["no error output"])[-1]
        raise RenderError(f"ffmpeg could not cut {dest.name}: {detail}")
    tmp.replace(dest)
    return dest


def export_clips(
    sermon: Sermon,
    clips: Sequence[CandidateRow],
    out_dir: Path,
    ffmpeg: Path | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[Path]:
    """Write the cut list (JSON, CSV) and, with ffmpeg, one MP4 per approved clip. The clips
    are numbered in the order given."""
    if not clips:
        raise RenderError("No approved clips to export.")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = [out_dir / "clips.json", out_dir / "clips.csv"]
    written[0].write_text(to_json(sermon, clips), encoding="utf-8")
    written[1].write_text(to_csv(clips), encoding=CSV_ENCODING, newline="")
    if ffmpeg is None:
        return written
    source = Path(sermon.source_path)
    if not source.is_file():
        raise RenderError(f"The original video is no longer at {source}.")
    for n, c in enumerate(clips, start=1):
        name = clip_filename(n, c)
        if progress:
            progress(n - 1, len(clips), name)
        assert c.start_time is not None and c.end_time is not None
        written.append(render_clip(ffmpeg, source, c.start_time, c.end_time, out_dir / name))
    if progress:
        progress(len(clips), len(clips), "done")
    return written


def probe_codec(ffprobe: Path, video: Path) -> str | None:
    """The first video stream's codec name (h264, hevc, prores...), or None."""
    result = subprocess.run(
        [
            str(ffprobe), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1", str(video),
        ],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    name = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
    return name if re.fullmatch(r"[a-z0-9_]+", name) else None


BROWSER_CODECS = {"h264", "hevc", "vp9", "av1", "vp8"}


def make_proxy(
    ffmpeg: Path,
    source: Path,
    dest: Path,
    duration: float | None,
    progress: Callable[[float], None] | None = None,
) -> Path:
    """A 720p H.264 copy that browsers play; the timeline is the same as the original."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".partial.mp4")
    cmd = [
        str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source), "-vf", "scale=-2:720",
        "-c:v", "libx264", "-crf", "23", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        "-progress", "pipe:1", "-nostats", str(tmp),
    ]  # fmt: skip
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert process.stdout is not None
    for line in process.stdout:
        if line.startswith("out_time_us=") and duration and progress:
            with contextlib.suppress(ValueError):
                progress(min(1.0, int(line.split("=")[1]) / 1e6 / duration))
    code = process.wait()
    if code != 0:
        tmp.unlink(missing_ok=True)
        err = process.stderr.read() if process.stderr else ""
        raise RenderError(f"ffmpeg could not make the preview copy: {err.strip()[-200:]}")
    tmp.replace(dest)
    return dest
