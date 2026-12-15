"""Face detection with YuNet (MIT, OpenCV model zoo), run on the ONNX runtime that
faster-whisper already brings. No OpenCV needed."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2026may.onnx"
STRIDES = (8, 16, 32)


@dataclass(frozen=True)
class Face:
    x: float
    y: float
    w: float
    h: float
    """Box in pixels of the analysed image."""
    score: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2


@cache
def _session():  # type: ignore[no-untyped-def]
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    return ort.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


def _nms(faces: list[Face], threshold: float = 0.3) -> list[Face]:
    kept: list[Face] = []
    for f in sorted(faces, key=lambda f: -f.score):
        overlap = False
        for k in kept:
            ix = max(0.0, min(f.x + f.w, k.x + k.w) - max(f.x, k.x))
            iy = max(0.0, min(f.y + f.h, k.y + k.h) - max(f.y, k.y))
            inter = ix * iy
            union = f.w * f.h + k.w * k.h - inter
            if union > 0 and inter / union > threshold:
                overlap = True
                break
        if not overlap:
            kept.append(f)
    return kept


def detect(image_bgr: np.ndarray, min_score: float = 0.6) -> list[Face]:
    """Faces in an HxWx3 BGR uint8 image."""
    h, w = image_bgr.shape[:2]
    ph, pw = -(-h // 32) * 32, -(-w // 32) * 32  # pad to multiples of 32
    padded = np.zeros((ph, pw, 3), np.float32)
    padded[:h, :w] = image_bgr
    blob = padded.transpose(2, 0, 1)[None]
    session = _session()
    names = [o.name for o in session.get_outputs()]
    out = dict(zip(names, session.run(None, {session.get_inputs()[0].name: blob}), strict=True))
    faces = []
    for s in STRIDES:
        cols, rows = pw // s, ph // s
        cls = np.clip(out[f"cls_{s}"][0, :, 0], 0, 1)
        obj = np.clip(out[f"obj_{s}"][0, :, 0], 0, 1)
        score = np.sqrt(cls * obj)
        keep = np.nonzero(score >= min_score)[0]
        box = out[f"bbox_{s}"][0]
        for i in keep:
            r, c = divmod(int(i), cols)
            if r >= rows:
                continue
            cx, cy = (c + box[i, 0]) * s, (r + box[i, 1]) * s
            bw, bh = float(np.exp(box[i, 2]) * s), float(np.exp(box[i, 3]) * s)
            faces.append(Face(float(cx - bw / 2), float(cy - bh / 2), bw, bh, float(score[i])))
    return [f for f in _nms(faces) if f.x < w and f.y < h]
