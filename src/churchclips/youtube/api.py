"""One request to Google, and what its refusals mean in plain words.

Errors never carry the address that was asked for: an upload's address works like a key.
"""

from __future__ import annotations

from typing import Any

import httpx2

NO_CHANNEL = "This Google account has no YouTube channel. Create one at youtube.com first."
_LIMIT = "YouTube's upload limit for today has been reached. Try again tomorrow."
_WORDS = "YouTube refused the title or description. Change it and try again."
_REASONS = {
    "invalid_grant": "Your YouTube sign-in has ended. Reconnect it in Settings → YouTube.",
    "invalid_client": "Google didn't accept the client ID or client secret. Check them both.",
    "quotaExceeded": _LIMIT,
    "rateLimitExceeded": _LIMIT,
    "uploadLimitExceeded": _LIMIT,
    "invalidTitle": _WORDS,
    "invalidDescription": _WORDS,
    "youtubeSignupRequired": NO_CHANNEL,
}


class YouTubeError(Exception):
    """Google said no or couldn't be reached, as a sentence for the page. ``status`` is 0
    when there was no answer; ``reason`` is Google's short code, if it gave one."""

    def __init__(self, message: str, status: int = 0, reason: str = "") -> None:
        super().__init__(message)
        self.status, self.reason = status, reason


def refusal(response: httpx2.Response) -> YouTubeError:
    """What a refusal says. The two shapes are the API's and the sign-in's."""
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        error = None
    reason = message = ""
    if isinstance(error, dict):
        first = (error.get("errors") or [{}])[0]
        reason = str(first.get("reason") or "") if isinstance(first, dict) else ""
        if not reason:  # newer Google services put it here
            details = [d for d in error.get("details") or [] if isinstance(d, dict)]
            reason = next((str(d["reason"]) for d in details if d.get("reason")), "")
        message = str(error.get("message") or "")
    elif isinstance(error, str):
        reason = message = error
    said = _REASONS.get(reason) or f"YouTube said no: {message or f'error {response.status_code}'}"
    return YouTubeError(said, response.status_code, reason)


def call(
    http: httpx2.Client, method: str, url: str, *, token: str | None = None, **kwargs: Any
) -> httpx2.Response:
    """Ask, and give the answer. Raises ``YouTubeError`` for a refusal or no connection."""
    headers = dict(kwargs.pop("headers", None) or {})
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = http.request(method, url, headers=headers, **kwargs)
    except httpx2.HTTPError:
        raise YouTubeError("Couldn't reach YouTube. Check the internet connection.") from None
    if response.status_code >= 400:
        raise refusal(response)
    return response
