# /// script
# requires-python = ">=3.12"
# ///
"""M0 spike (throwaway): compare the transcripts of one sermon across engines and models.

    uv run --script spikes/finder/compare.py spikes/finder/out/<sermon>

Prints a markdown report: run timings, then for each pair of runs the share of words
that agree and how far apart the matched words' start and end times are.
"""

from __future__ import annotations

import itertools
import json
import re
import statistics
import sys
from difflib import SequenceMatcher
from pathlib import Path


def norm(word: str) -> str:
    return re.sub(r"[^a-z0-9']", "", word.lower())


def pct(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))]


def tc(seconds: float) -> str:
    m, s = divmod(seconds, 60)
    return f"{int(m):02d}:{s:05.2f}"


def load(sermon_dir: Path) -> dict[str, dict]:
    runs = {}
    for f in sorted(sermon_dir.glob("*-large-v3*.json")):
        runs[f.stem] = json.loads(f.read_text())
    return runs


def compare(a: dict, b: dict) -> dict:
    wa = [w for w in a["words"] if norm(w["text"])]
    wb = [w for w in b["words"] if norm(w["text"])]
    sm = SequenceMatcher(
        None, [norm(w["text"]) for w in wa], [norm(w["text"]) for w in wb], autojunk=False
    )
    pairs = [
        (wa[blk.a + k], wb[blk.b + k]) for blk in sm.get_matching_blocks() for k in range(blk.size)
    ]
    ds = [abs(x["start"] - y["start"]) for x, y in pairs]
    de = [abs(x["end"] - y["end"]) for x, y in pairs]
    worst = sorted(
        pairs,
        key=lambda p: -max(abs(p[0]["start"] - p[1]["start"]), abs(p[0]["end"] - p[1]["end"])),
    )[:10]
    return {
        "matched": len(pairs),
        "match_a": len(pairs) / max(1, len(wa)),
        "match_b": len(pairs) / max(1, len(wb)),
        "start_med": statistics.median(ds) if ds else float("nan"),
        "start_p90": pct(ds, 0.9),
        "start_max": max(ds, default=float("nan")),
        "end_med": statistics.median(de) if de else float("nan"),
        "end_p90": pct(de, 0.9),
        "end_max": max(de, default=float("nan")),
        "over_half_second": sum(1 for x, y in zip(ds, de, strict=True) if max(x, y) > 0.5),
        "worst": worst,
    }


def odd_words(run: dict) -> int:
    return sum(1 for w in run["words"] if w["end"] <= w["start"])


def main() -> None:
    sermon_dir = Path(sys.argv[1])
    runs = load(sermon_dir)
    print(f"# {sermon_dir.name}\n")
    print("| run | words | zero/neg length | load s | transcribe s | RTF | peak RSS GB |")
    print("|---|---|---|---|---|---|---|")
    for name, r in runs.items():
        print(
            f"| {name} | {r['word_count']} | {odd_words(r)} | {r['load_seconds']} | "
            f"{r['transcribe_seconds']} | {r['real_time_factor']} | {r['peak_rss_gb']} |"
        )
    print()
    print("| A vs B | matched | %A | %B | Δstart med/p90/max | Δend med/p90/max | >0.5 s |")
    print("|---|---|---|---|---|---|---|")
    results = {}
    for a, b in itertools.combinations(runs, 2):
        c = compare(runs[a], runs[b])
        results[(a, b)] = c
        print(
            f"| {a} vs {b} | {c['matched']} | {c['match_a']:.1%} | {c['match_b']:.1%} | "
            f"{c['start_med']:.3f} / {c['start_p90']:.3f} / {c['start_max']:.2f} | "
            f"{c['end_med']:.3f} / {c['end_p90']:.3f} / {c['end_max']:.2f} | "
            f"{c['over_half_second']} |"
        )
    for (a, b), c in results.items():
        print(f"\n## Largest gaps: {a} vs {b}\n")
        for x, y in c["worst"]:
            print(
                f"- `{x['text'].strip()}` A {tc(x['start'])} to {tc(x['end'])} · "
                f"B {tc(y['start'])} to {tc(y['end'])}"
            )


if __name__ == "__main__":
    main()
