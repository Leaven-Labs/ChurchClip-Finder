# /// script
# requires-python = ">=3.12"
# ///
"""M0 spike (throwaway): word timings -> numbered sentences (a cut-down ROADMAP 4.2).

    uv run --script spikes/finder/sentences.py spikes/finder/out/<sermon>/<engine>-<model>.json

Writes sentences.json next to the input.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "st.", "vs.", "etc.", "e.g.", "i.e."}
MAX_SECONDS = 20.0
MIN_SPLIT_PAUSE = 0.5


def ends_sentence(word: str) -> bool:
    w = word.strip()
    return w.endswith((".", "?", "!")) and w.lower() not in ABBREVIATIONS


def split_long(words: list[dict]) -> list[list[dict]]:
    """Split a sentence over MAX_SECONDS at its longest pause, else at the comma nearest
    the middle. Recurses until every piece fits (or cannot be split)."""
    if len(words) < 2 or words[-1]["end"] - words[0]["start"] <= MAX_SECONDS:
        return [words]
    gaps = [(words[i + 1]["start"] - words[i]["end"], i) for i in range(len(words) - 1)]
    pause, at = max(gaps)
    if pause < MIN_SPLIT_PAUSE:
        mid = len(words) / 2
        commas = [i for i in range(len(words) - 1) if words[i]["text"].strip().endswith(",")]
        if not commas:
            return [words]
        at = min(commas, key=lambda i: abs(i - mid))
    return split_long(words[: at + 1]) + split_long(words[at + 1 :])


def main() -> None:
    src = Path(sys.argv[1])
    run = json.loads(src.read_text())
    words = [w for w in run["words"] if w["text"].strip()]

    groups: list[list[dict]] = []
    current: list[dict] = []
    for w in words:
        current.append(w)
        if ends_sentence(w["text"]):
            groups.append(current)
            current = []
    if current:
        groups.append(current)

    pieces = [p for g in groups for p in split_long(g)]
    sentences = []
    for i, p in enumerate(pieces):
        sentences.append(
            {
                "index": i,
                "start": p[0]["start"],
                "end": p[-1]["end"],
                "text": "".join(w["text"] for w in p).strip(),
                "words": p,
            }
        )
    for i, s in enumerate(sentences):
        s["pause_before"] = round(s["start"] - sentences[i - 1]["end"], 3) if i else None
        nxt = sentences[i + 1]["start"] if i + 1 < len(sentences) else None
        s["pause_after"] = round(nxt - s["end"], 3) if nxt is not None else None

    out = src.parent / "sentences.json"
    out.write_text(
        json.dumps({"source": src.name, "video": run["video"], "sentences": sentences}, indent=1)
    )
    longest = max(s["end"] - s["start"] for s in sentences)
    print(f"{out}: {len(sentences)} sentences (longest {longest:.1f}s)")


if __name__ == "__main__":
    main()
