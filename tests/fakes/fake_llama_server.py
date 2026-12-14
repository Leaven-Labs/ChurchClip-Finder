"""Stands in for llama-server in tests: same flags, a tiny OpenAI-compatible API."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--version", action="store_true")
parser.add_argument("--model")
parser.add_argument("--alias")
parser.add_argument("--host")
parser.add_argument("--port", type=int)
args, _ = parser.parse_known_args()

if args.version:
    print("version: fake")
    sys.exit(0)
if os.environ.get("FAKE_LLAMA_FAIL"):
    print("error: failed to load model: out of memory", flush=True)
    sys.exit(3)
assert args.host == "127.0.0.1", "must bind to localhost only"
started = time.monotonic()
record = os.environ.get("FAKE_LLAMA_RECORD")
if record:
    Path(record).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a: object) -> None:
        pass

    def _send(self, code: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            loading = time.monotonic() - started < 0.6
            self._send(503 if loading else 200, {"status": "loading" if loading else "ok"})
        elif self.path == "/v1/models":
            self._send(200, {"data": [{"id": args.alias}]})
        else:
            self._send(404, {})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        self._send(
            200,
            {
                "model": body["model"],
                "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )


HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
