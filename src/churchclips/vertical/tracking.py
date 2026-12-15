"""Following the preacher: find his face a couple of times a second, then move the
9:16 window like a camera operator would (a dead zone, a speed limit, easing)."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from churchclips.vertical.faces import Face, detect

SAMPLE_FPS = 2.0
ANALYSIS_W, ANALYSIS_H = 960, 540
MAX_JUMP = 0.2
"""A face further than this (share of the frame width) from where he just was is
someone else, unless he has been lost for a while."""
REACQUIRE_AFTER = 2.0
DEAD_ZONE = 0.3
"""How far (share of the window's width) he may drift from the window's center before
it moves."""
MAX_SPEED = 0.12
"""Fastest pan, in frame widths per second."""
EASE_SECONDS = 1.0


class TrackingError(RuntimeError):
    pass


@dataclass(frozen=True)
class Track:
    """Where the window's center is (0 = left, 1 = right) at evenly spaced times."""

    times: list[float]
    centers: list[float]
    found: float
    """Share of samples in which the preacher's face was found."""

    def at(self, t: float) -> float:
        return float(np.interp(t, self.times, self.centers))

    def to_json(self) -> dict:
        return {"times": self.times, "centers": self.centers, "found": self.found}

    @classmethod
    def from_json(cls, data: dict) -> Track:
        return cls(list(data["times"]), list(data["centers"]), float(data["found"]))


def sample_frames(ffmpeg: Path, source: Path, start: float, seconds: float) -> np.ndarray:
    """Frames of [start, start+seconds) at 2 per second, as NxHxWx3 BGR."""
    result = subprocess.run(
        [
            str(ffmpeg), "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}",
            "-i", str(source), "-an",
            "-vf", f"fps={SAMPLE_FPS},scale={ANALYSIS_W}:{ANALYSIS_H}",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
        ],
        capture_output=True, check=False, timeout=600,
    )  # fmt: skip
    size = ANALYSIS_W * ANALYSIS_H * 3
    if result.returncode != 0 or len(result.stdout) < size:
        raise TrackingError("Could not read frames from the video to follow the preacher.")
    n = len(result.stdout) // size
    return np.frombuffer(result.stdout[: n * size], np.uint8).reshape(n, ANALYSIS_H, ANALYSIS_W, 3)


def follow_faces(
    detections: Sequence[Sequence[Face]], start_center: float, width: int = ANALYSIS_W
) -> tuple[list[float | None], float]:
    """Which face is the preacher in each sample: the one nearest to where he just was,
    starting from where the person put the window. None when he isn't found."""
    where = start_center
    lost_for = 0.0
    out: list[float | None] = []
    for faces in detections:
        centers = sorted((f.cx / width for f in faces), key=lambda c: abs(c - where))
        limit = MAX_JUMP if lost_for < REACQUIRE_AFTER else 0.45
        if centers and abs(centers[0] - where) <= limit:
            where, lost_for = centers[0], 0.0
            out.append(where)
        else:
            lost_for += 1 / SAMPLE_FPS
            out.append(None)
    found = sum(c is not None for c in out) / len(out) if out else 0.0
    return out, found


def camera_path(targets: Sequence[float | None], start_center: float, window: float) -> list[float]:
    """Window centers that keep the preacher in view without chasing every sway: hold
    while he is within the dead zone, pan toward him at a limited speed, then ease."""
    dt = 1 / SAMPLE_FPS
    half_zone = DEAD_ZONE * window / 2
    first = next((t for t in targets if t is not None), start_center)
    camera, path = first, []
    for target in targets:
        if target is not None:
            offset = target - camera
            if abs(offset) > half_zone:
                step = offset - np.sign(offset) * half_zone
                camera += float(np.clip(step, -MAX_SPEED * dt, MAX_SPEED * dt))
        path.append(camera)
    if len(path) > 2:  # ease: a centered moving average
        k = max(1, int(EASE_SECONDS * SAMPLE_FPS))
        padded = np.pad(np.array(path), k, mode="edge")
        path = list(np.convolve(padded, np.ones(2 * k + 1) / (2 * k + 1), mode="valid"))
    lo, hi = window / 2, 1 - window / 2
    return [float(min(hi, max(lo, c))) for c in path]


def track(
    ffmpeg: Path, source: Path, start: float, end: float, start_center: float, window: float
) -> Track:
    frames = sample_frames(ffmpeg, source, start, end - start)
    detections = [detect(frame) for frame in frames]
    targets, found = follow_faces(detections, start_center)
    centers = camera_path(targets, start_center, window)
    return Track([i / SAMPLE_FPS for i in range(len(centers))], centers, found)


def sendcmd_script(
    track: Track, source_w: int, crop_w: int, seconds: float, fps: int, name: str
) -> str:
    """One crop position per output frame, for ffmpeg's sendcmd filter."""
    lines = []
    for n in range(int(seconds * fps) + 1):
        t = n / fps
        x = round(track.at(t) * source_w - crop_w / 2)
        x = max(0, min(source_w - crop_w, x))
        lines.append(f"{t:.4f} {name} x {x - x % 2};")
    return "\n".join(lines) + "\n"
