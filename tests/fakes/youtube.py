"""A stand-in for Google's sign-in and YouTube's API. Nothing leaves the test."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx2

from churchclips.youtube.auth import SCOPES

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=UPLOAD-KEY"


def error(status: int, reason: str = "", message: str = "No.") -> httpx2.Response:
    return httpx2.Response(
        status, json={"error": {"message": message, "errors": [{"reason": reason}]}}
    )


class FakeYouTube:
    """Answers like Google does. ``trouble`` may answer (or raise) in its place."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.token_answer: dict[str, Any] = {
            "access_token": "ACCESS-1",
            "refresh_token": "REFRESH",
            "expires_in": 3600,
            "scope": " ".join(SCOPES),
        }
        self.tokens_given = 0
        self.revoked: list[str] = []
        self.channels: list[dict[str, Any]] = [{"id": "UC1", "snippet": {"title": "Our Church"}}]
        self.sessions: list[dict[str, Any]] = []
        """The metadata each upload was started with."""
        self.received = b""
        self.videos: list[bytes] = []
        self.thumbnails: list[tuple[str, str, bytes]] = []
        self.stats: dict[str, dict[str, Any]] = {}
        """What YouTube knows of each video, as its API gives it."""
        self.weeks: dict[str, int] = {}
        """Views in the dates that are asked for."""
        self.analytics_on = True
        self.size = 0
        self.privacy: str | None = None
        """What YouTube makes the video, when not what was asked."""
        self.trouble: Callable[[httpx2.Request], httpx2.Response | None] = lambda request: None
        self.hold: threading.Event | None = None
        """While set to an event, pieces wait for it."""
        self.uploading = 0
        self.most_at_once = 0

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self.answer))

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        request.read()
        self.requests.append(request)
        instead = self.trouble(request)
        if instead is not None:
            return instead
        url = request.url
        if str(url) == REVOKE_URL:
            self.revoked.append(form(request)["token"])
            return httpx2.Response(200, json={})
        if str(url) == TOKEN_URL:
            self.tokens_given += 1
            answer = dict(self.token_answer)
            if form(request).get("grant_type") == "refresh_token":
                answer.pop("refresh_token", None)
                answer["access_token"] = f"ACCESS-{self.tokens_given}"
            return httpx2.Response(200, json=answer)
        if url.path == "/youtube/v3/channels":
            return httpx2.Response(200, json={"items": self.channels})
        if url.path == "/youtube/v3/videos":
            ids = url.params["id"].split(",")
            items = [{"id": i} | self.stats[i] for i in ids if i in self.stats]
            return httpx2.Response(200, json={"items": items})
        if url.path == "/v2/reports":
            if not self.analytics_on:
                return error(403, "accessNotConfigured")
            ids = url.params["filters"].removeprefix("video==").split(",")
            rows = [[i, self.weeks[i]] for i in ids if i in self.weeks]
            return httpx2.Response(200, json={"rows": rows} if rows else {})
        if url.path == "/upload/youtube/v3/thumbnails/set":
            self.thumbnails.append(
                (url.params["videoId"], request.headers["Content-Type"], request.content)
            )
            return httpx2.Response(200, json={"items": []})
        if url.path == "/upload/youtube/v3/videos" and request.method == "POST":
            self.sessions.append(json.loads(request.content))
            self.received = b""
            self.size = int(request.headers["X-Upload-Content-Length"])
            return httpx2.Response(200, headers={"Location": SESSION})
        if url.path == "/upload/youtube/v3/videos" and request.method == "PUT":
            return self.piece(request)
        if request.method == "DELETE":
            return httpx2.Response(499)
        return httpx2.Response(404)

    def piece(self, request: httpx2.Request) -> httpx2.Response:
        self.uploading += 1
        self.most_at_once = max(self.most_at_once, self.uploading)
        try:
            if self.hold is not None:
                self.hold.wait(10)
            else:
                time.sleep(0)
            where = request.headers["Content-Range"].removeprefix("bytes ").split("/")[0]
            if where != "*":
                start = int(where.split("-")[0])
                assert start <= len(self.received), "a gap in the video"
                self.received = self.received[:start] + request.content
            return self.state()
        finally:
            self.uploading -= 1

    def state(self) -> httpx2.Response:
        if len(self.received) < self.size:
            headers = {"Range": f"bytes=0-{len(self.received) - 1}"} if self.received else {}
            return httpx2.Response(308, headers=headers)
        if not self.videos or self.videos[-1] is not self.received:
            self.videos.append(self.received)
        status = dict(self.sessions[-1]["status"])
        if self.privacy:
            status["privacyStatus"] = self.privacy
        return httpx2.Response(200, json={"id": f"VIDEO{len(self.videos)}", "status": status})


def form(request: httpx2.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
