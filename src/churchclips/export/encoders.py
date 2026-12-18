"""Which H.264 encoder the ffmpeg in use has.

x264 is GPL, so the LGPL ffmpeg inside the Mac app doesn't have it; there, Apple's
VideoToolbox encoder (hardware, LGPL-compatible) does the work. An ffmpeg from Homebrew
has x264, which gives the best quality per byte.
"""

from __future__ import annotations

import subprocess
from functools import cache
from pathlib import Path


@cache
def available_encoders(ffmpeg: Path) -> frozenset[str]:
    try:
        out = subprocess.run(
            [str(ffmpeg), "-hide_banner", "-encoders"],
            capture_output=True, text=True, check=False, timeout=30,
        ).stdout  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    names = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
            names.add(parts[1])
    return frozenset(names)


@cache
def encoder_works(ffmpeg: Path, encoder: str) -> bool:
    """Can this encoder make a tiny clip here? Media Foundation is listed by every Windows
    build of ffmpeg but missing from Windows "N" editions and servers."""
    try:
        run = subprocess.run(
            [str(ffmpeg), "-nostdin", "-v", "error", "-f", "lavfi",
             "-i", "color=c=black:s=128x128:d=0.2", "-c:v", encoder, "-f", "null", "-"],
            capture_output=True, check=False, timeout=60,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return False
    return run.returncode == 0


def h264_args(ffmpeg: Path, crf: int = 18, bitrate: str = "12M", fast: bool = False) -> list[str]:
    """Output options for H.264 video with the best encoder this ffmpeg has. ``fast`` is for
    drafts: quicker to make, and good enough to look at."""
    encoders = available_encoders(ffmpeg)
    if "libx264" in encoders or not encoders:
        # x264, or an ffmpeg we couldn't ask (the render's own error will explain).
        preset = "veryfast" if fast else "medium"
        return ["-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p"]
    if "h264_videotoolbox" in encoders:
        return [
            "-c:v", "h264_videotoolbox", "-b:v", bitrate, "-allow_sw", "1",
            "-profile:v", "high", "-pix_fmt", "yuv420p",
        ]  # fmt: skip
    if "h264_mf" in encoders and encoder_works(ffmpeg, "h264_mf"):  # Windows Media Foundation
        return ["-c:v", "h264_mf", "-b:v", bitrate, "-pix_fmt", "yuv420p"]
    if "libopenh264" in encoders:
        return ["-c:v", "libopenh264", "-b:v", bitrate, "-pix_fmt", "yuv420p"]
    raise RuntimeError(
        f"The ffmpeg at {ffmpeg} has no H.264 encoder (x264, VideoToolbox, Media "
        "Foundation or OpenH264)."
    )
