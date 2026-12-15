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


def h264_args(ffmpeg: Path, crf: int = 18, bitrate: str = "12M") -> list[str]:
    """Output options for H.264 video with the best encoder this ffmpeg has."""
    encoders = available_encoders(ffmpeg)
    if "libx264" in encoders or not encoders:
        # x264, or an ffmpeg we couldn't ask (the render's own error will explain).
        return ["-c:v", "libx264", "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p"]
    if "h264_videotoolbox" in encoders:
        return [
            "-c:v", "h264_videotoolbox", "-b:v", bitrate, "-allow_sw", "1",
            "-profile:v", "high", "-pix_fmt", "yuv420p",
        ]  # fmt: skip
    if "h264_mf" in encoders:  # Windows Media Foundation
        return ["-c:v", "h264_mf", "-b:v", bitrate, "-pix_fmt", "yuv420p"]
    if "libopenh264" in encoders:
        return ["-c:v", "libopenh264", "-b:v", bitrate, "-pix_fmt", "yuv420p"]
    raise RuntimeError(
        f"The ffmpeg at {ffmpeg} has no H.264 encoder (x264, VideoToolbox, Media "
        "Foundation or OpenH264)."
    )
