"""Signing in to YouTube: OAuth for desktop apps, in the computer's own browser.

The church makes its own OAuth client in Google Cloud, so the app talks to Google directly
and nothing passes through anyone else's server. The client secret and the refresh token go
to the keychain (``vault``); access tokens stay in memory.

Adapted from Stream Scheduler's youtube.py (MIT, the same author).
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2

from churchclips.youtube.api import NO_CHANNEL, YouTubeError, call
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, Vault, VaultError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)
"""Send videos, and read the channel's name. Nothing that could change or delete a video."""

_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>ChurchClips Finder</title>
<body style="font-family:system-ui,sans-serif;text-align:center;padding-top:18vh">
<h1>%s</h1><p>You can close this tab and go back to ChurchClips Finder.</p></body></html>"""


@dataclass(frozen=True)
class Tokens:
    refresh_token: str = field(repr=False)
    access_token: str = field(repr=False)


@dataclass(frozen=True)
class Channel:
    id: str
    title: str


class SignIn:
    """One sign-in. ``start`` gives the address to open in the browser; ``wait`` returns the
    tokens. Google sends the browser back to a listener on 127.0.0.1 that runs only for the
    sign-in. ``state`` proves the answer is to our question; the PKCE verifier proves to
    Google that whoever asks for the tokens started the sign-in."""

    def __init__(self, client_id: str, client_secret: str) -> None:
        self._client_id, self._client_secret = client_id.strip(), client_secret.strip()
        self._state = secrets.token_urlsafe(24)
        self._verifier = secrets.token_urlsafe(64)
        self._answer: dict[str, str] | None = None
        self._cancelled = False
        self._server: http.server.HTTPServer | None = None
        self._redirect = ""

    def start(self) -> str:
        signin = self

        class Handler(http.server.BaseHTTPRequestHandler):
            timeout = 5  # a connection that says nothing can't hold up the sign-in

            def do_GET(self) -> None:
                query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                if "state" not in query:  # the browser asking for an icon, or a stranger
                    self.send_error(404)
                    return
                ours = secrets.compare_digest(query["state"].encode(), signin._state.encode())
                signin._answer = query if ours else {"error": "state"}
                done = ours and "code" in query
                page = _PAGE % ("Signed in" if done else "The sign-in did not finish")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(page.encode())

            def log_message(self, format: str, *args: object) -> None:
                pass  # the address holds the code

        self._server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self._server.timeout = 0.25
        self._redirect = f"http://127.0.0.1:{self._server.server_address[1]}"
        digest = hashlib.sha256(self._verifier.encode()).digest()
        query = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "state": self._state,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "access_type": "offline",  # with consent: Google gives a lasting sign-in
            "prompt": "consent",
        }
        return f"{AUTH_URL}?{urlencode(query)}"

    def cancel(self) -> None:
        self._cancelled = True

    def wait(self, http: httpx2.Client, timeout: float = 300) -> Tokens:
        """Wait for the browser to come back, then ask Google for the tokens."""
        assert self._server is not None, "start() comes first"
        deadline = time.monotonic() + timeout
        try:
            while self._answer is None:
                if self._cancelled:
                    raise YouTubeError("The sign-in was cancelled.")
                if time.monotonic() > deadline:
                    raise YouTubeError("No answer from the browser. Please try again.")
                self._server.handle_request()
        finally:
            self._server.server_close()
        if "code" not in self._answer:
            if self._answer.get("error") == "access_denied":
                raise YouTubeError("Access was not allowed in the browser.")
            raise YouTubeError("The sign-in did not finish. Please try again.")
        answer = call(
            http,
            "POST",
            TOKEN_URL,
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "code": self._answer["code"],
                "code_verifier": self._verifier,
                "grant_type": "authorization_code",
                "redirect_uri": self._redirect,
            },
        ).json()
        if not set(SCOPES) <= set(str(answer.get("scope", "")).split()):
            raise YouTubeError(
                "Google didn't give both permissions. Sign in again and tick every box."
            )
        if not answer.get("refresh_token"):
            raise YouTubeError("Google did not give a long-term sign-in. Please try again.")
        return Tokens(answer["refresh_token"], answer["access_token"])


def channel(http: httpx2.Client, token: str) -> Channel:
    """The channel the person signed in to."""
    query = {"part": "snippet", "mine": "true"}
    items = call(http, "GET", CHANNELS_URL, token=token, params=query).json().get("items")
    if not items:
        raise YouTubeError(NO_CHANNEL)
    return Channel(items[0]["id"], items[0]["snippet"]["title"])


class Access:
    """Access tokens from the saved sign-in, about an hour each, kept in memory."""

    def __init__(self, http: httpx2.Client, client_id: str, vault: Vault) -> None:
        self._http, self._client_id, self._vault = http, client_id, vault
        self._token, self._until = "", 0.0
        self._lock = threading.Lock()

    def token(self, *, fresh: bool = False) -> str:
        with self._lock:
            if fresh or not self._token or time.monotonic() >= self._until - 60:
                try:
                    secret = self._vault.get(CLIENT_SECRET)
                    refresh = self._vault.get(REFRESH_TOKEN)
                except VaultError as exc:
                    raise YouTubeError(str(exc), 400) from None  # waiting won't help
                if not (self._client_id and secret and refresh):
                    raise YouTubeError(
                        "Connect your YouTube channel in Settings → YouTube first.", 400
                    )
                answer = call(
                    self._http,
                    "POST",
                    TOKEN_URL,
                    data={
                        "client_id": self._client_id,
                        "client_secret": secret,
                        "refresh_token": refresh,
                        "grant_type": "refresh_token",
                    },
                ).json()
                self._token = answer["access_token"]
                self._until = time.monotonic() + float(answer.get("expires_in", 3600))
            return self._token
