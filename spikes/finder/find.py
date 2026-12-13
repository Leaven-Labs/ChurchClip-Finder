# ruff: noqa: RUF001  (en dashes in human-readable output are intended)
# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.27", "pydantic>=2.9"]
# ///
"""M0 spike (throwaway): one LLM call proposes clips; code cuts them from the transcript.

    uv run --script spikes/finder/find.py spikes/finder/out/<sermon>/sentences.json \
        [--base-url http://localhost:1234/v1] [--model qwen/qwen4-35b-a3b]

The model returns sentence indices only. Every time and every word shown comes from
sentences.json. Writes candidates.md, candidates.json, llm_raw.json and watch.html next
to the input.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import time
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ValidationError

HERE = Path(__file__).resolve().parent
PROMPT = HERE / "prompt_draft.md"
MIN_S, MAX_S = 20.0, 45.0
CONNECTIVES = {
    "and",
    "but",
    "so",
    "because",
    "which",
    "he",
    "she",
    "they",
    "it",
    "this",
    "that",
    "that's",
    "these",
    "those",
    "then",
    "or",
}
BACK_REFERENCES = (
    "as i said",
    "like i said",
    "like i mentioned",
    "as i mentioned",
    "earlier",
    "remember when",
    "i told you",
)


class Candidate(BaseModel):
    start: int
    end: int
    kind: Literal["one-liner", "story", "application", "question", "reframe", "other"]
    idea: str
    why: str
    title: str


class Candidates(BaseModel):
    candidates: list[Candidate]


def tc(seconds: float) -> str:
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:04.1f}" if h else f"{int(m):02d}:{s:04.1f}"


def numbered(sentences: list[dict]) -> str:
    # Start times let the model judge length by subtraction; only its indices are used.
    return "\n".join(
        f"[{s['index']}] ({tc(s['start'])}, {s['end'] - s['start']:.1f}s) {s['text']}"
        for s in sentences
    )


def call(base_url: str, model: str, system: str, user: str) -> tuple[dict, float]:
    body = {
        "model": model,
        "temperature": 0.3,
        "max_tokens": 32000,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "candidates",
                "strict": True,
                "schema": Candidates.model_json_schema(),
            },
        },
    }
    t0 = time.perf_counter()
    r = httpx.post(f"{base_url}/chat/completions", json=body, timeout=1800)
    r.raise_for_status()
    return r.json(), time.perf_counter() - t0


def cut_points(sentences: list[dict], a: int, b: int) -> tuple[float, float]:
    """ROADMAP 4.7: start at the later of (mid-pause before) and (first word - 0.3 s);
    end at the earlier of (mid-pause after) and (last word + 0.6 s)."""
    first, last = sentences[a], sentences[b]
    start = first["start"] - 0.3
    if first["pause_before"] is not None:
        start = max(start, first["start"] - first["pause_before"] / 2)
    end = last["end"] + 0.6
    if last["pause_after"] is not None:
        end = min(end, last["end"] + last["pause_after"] / 2)
    return max(0.0, start), end


def check(c: Candidate, sentences: list[dict]) -> tuple[list[str], list[str]]:
    rejected, flags = [], []
    if not (0 <= c.start <= c.end < len(sentences)):
        return [f"indices out of range or reversed ({c.start}–{c.end})"], flags
    start, end = cut_points(sentences, c.start, c.end)
    length = end - start
    if length < MIN_S:
        rejected.append(f"too short ({length:.1f}s)")
    if length > MAX_S:
        rejected.append(f"too long ({length:.1f}s)")
    first_word = re.sub(r"[^a-z']", "", sentences[c.start]["text"].split()[0].lower())
    if first_word in CONNECTIVES:
        flags.append(f"opens with '{first_word}'")
    text = " ".join(s["text"] for s in sentences[c.start : c.end + 1]).lower()
    flags += [f"back-reference '{p}'" for p in BACK_REFERENCES if p in text]
    if len(c.title) > 60:
        flags.append(f"title {len(c.title)} chars")
    return rejected, flags


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("sentences", type=Path)
    p.add_argument(
        "--base-url", default=os.environ.get("SPIKE_LLM_BASE_URL", "http://localhost:1234/v1")
    )
    p.add_argument("--model", default="qwen/qwen4-35b-a3b")
    a = p.parse_args()

    data = json.loads(a.sentences.read_text())
    sentences, video = data["sentences"], Path(data["video"])
    system = PROMPT.read_text()
    user = "Sermon transcript:\n\n" + numbered(sentences)

    attempts = []
    parsed = None
    for _attempt in range(2):  # one retry on invalid output, then fail loudly
        resp, latency = call(a.base_url, a.model, system, user)
        content = resp["choices"][0]["message"].get("content") or ""
        attempts.append(
            {
                "latency_s": round(latency, 1),
                "usage": resp.get("usage"),
                "content": content,
                "reasoning": resp["choices"][0]["message"].get("reasoning_content"),
            }
        )
        try:
            parsed = Candidates.model_validate_json(content)
            break
        except ValidationError as e:
            attempts[-1]["error"] = str(e)
    out_dir = a.sentences.parent
    (out_dir / "llm_raw.json").write_text(
        json.dumps({"model": a.model, "prompt": PROMPT.name, "attempts": attempts}, indent=1)
    )
    if parsed is None:
        raise SystemExit(f"model returned invalid JSON twice; see {out_dir / 'llm_raw.json'}")

    rows = []
    for rank, c in enumerate(parsed.candidates, 1):
        rejected, flags = check(c, sentences)
        row = {"rank": rank, **c.model_dump(), "rejected": rejected, "flags": flags}
        if not rejected or not rejected[0].startswith("indices"):
            start, end = cut_points(sentences, c.start, c.end)
            row |= {
                "cut_start": round(start, 2),
                "cut_end": round(end, 2),
                "seconds": round(end - start, 1),
                "text": " ".join(s["text"] for s in sentences[c.start : c.end + 1]),
            }
        rows.append(row)
    (out_dir / "candidates.json").write_text(json.dumps(rows, indent=1))

    last = attempts[-1]
    md = [
        f"# Candidates: {video.stem}",
        "",
        f"Model `{a.model}`, prompt `{PROMPT.name}`, {len(attempts)} attempt(s), "
        f"latency {last['latency_s']} s, usage {last['usage']}",
        "",
        "| # | in | out | s | kind | title | status | why |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        status = "; ".join(r["rejected"]) or (
            "flag: " + "; ".join(r["flags"]) if r["flags"] else "ok"
        )
        if "cut_start" in r:
            md.append(
                f"| {r['rank']} | {tc(r['cut_start'])} | {tc(r['cut_end'])} | "
                f"{r['seconds']} | {r['kind']} | {r['title']} | {status} | {r['why']} |"
            )
        else:
            md.append(
                f"| {r['rank']} | – | – | – | {r['kind']} | {r['title']} | {status} | {r['why']} |"
            )
    md.append("")
    for r in rows:
        if "text" in r:
            md += [
                f"**{r['rank']}. {r['title']}** ({r['start']}–{r['end']}, {r['seconds']} s)",
                "",
                f"> {r['text']}",
                "",
            ]
    (out_dir / "candidates.md").write_text("\n".join(md))

    uri = f"/video/{out_dir.name}"  # served by serve.py; Safari blocks file:// video here
    cards = []
    for r in rows:
        if "cut_start" not in r:
            continue
        status = html.escape("; ".join(r["rejected"] + r["flags"]) or "ok")
        cards.append(
            f"<section><h2>{r['rank']}. {html.escape(r['title'])}</h2>"
            f"<p class=meta>{tc(r['cut_start'])} – {tc(r['cut_end'])} · {r['seconds']} s · "
            f"{r['kind']} · {html.escape(r['idea'])} · <b>{status}</b></p>"
            f"<video controls preload=none width=640 "
            f'src="{uri}#t={r["cut_start"]},{r["cut_end"]}"></video>'
            f"<p>{html.escape(r['why'])}</p><blockquote>{html.escape(r['text'])}</blockquote>"
            f"</section>"
        )
    (out_dir / "watch.html").write_text(
        "<!doctype html><meta charset=utf-8><title>Candidates</title>"
        "<style>body{font:15px/1.5 -apple-system,sans-serif;max-width:720px;margin:2em auto}"
        "section{border-top:1px solid #ccc;padding:1em 0}.meta{color:#555}"
        "blockquote{color:#333;margin:0;padding-left:1em;border-left:3px solid #ddd}</style>"
        f"<h1>{html.escape(video.stem)}</h1><p>Each player starts and stops at the clip's cut "
        "points (Safari honours the end time).</p>" + "".join(cards)
    )
    ok = sum(1 for r in rows if not r["rejected"])
    print(
        f"{len(rows)} candidates, {ok} pass length/index checks; latency {last['latency_s']} s;"
        f" wrote {out_dir / 'candidates.md'} and watch.html"
    )


if __name__ == "__main__":
    main()
