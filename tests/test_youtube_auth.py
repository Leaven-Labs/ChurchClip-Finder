"""Signing in to YouTube, with a stand-in for Google."""

from __future__ import annotations

import logging
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from churchclips.youtube.api import YouTubeError, call
from churchclips.youtube.auth import SCOPES, Access, SignIn, channel
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, MemoryVault
from tests.fakes.youtube import TOKEN_URL, FakeYouTube, error, form

CLIENT = "123.apps.googleusercontent.com"


def started() -> tuple[SignIn, dict[str, str]]:
    signin = SignIn(CLIENT, "SECRET")
    address = signin.start()
    assert address.startswith("https://accounts.google.com/")
    return signin, {k: v[0] for k, v in parse_qs(urlsplit(address).query).items()}


def come_back(asked: dict[str, str], query: str) -> None:
    """What the browser does after Google's page."""

    def visit() -> None:
        urllib.request.urlopen(f"{asked['redirect_uri']}/?{query}", timeout=5).read()

    threading.Thread(target=visit, daemon=True).start()


def signed_in(fake: FakeYouTube):  # type: ignore[no-untyped-def]
    signin, asked = started()
    come_back(asked, f"state={asked['state']}&code=CODE")
    return signin.wait(fake.client(), timeout=5)


def test_the_address_asks_for_two_permissions_and_comes_back_here() -> None:
    signin, asked = started()
    signin.cancel()
    assert asked["scope"].split() == list(SCOPES)
    assert set(SCOPES) == {
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.readonly",
    }
    assert asked["client_id"] == CLIENT
    assert asked["code_challenge_method"] == "S256" and asked["code_challenge"]
    assert (asked["access_type"], asked["prompt"]) == ("offline", "consent")
    assert asked["redirect_uri"].startswith("http://127.0.0.1:")
    with pytest.raises(YouTubeError, match="cancelled"):
        signin.wait(FakeYouTube().client(), timeout=5)


def test_a_sign_in_gives_the_tokens() -> None:
    fake = FakeYouTube()
    tokens = signed_in(fake)
    assert (tokens.refresh_token, tokens.access_token) == ("REFRESH", "ACCESS-1")
    sent = form(fake.requests[0])
    assert (sent["code"], sent["client_secret"], sent["grant_type"]) == (
        "CODE",
        "SECRET",
        "authorization_code",
    )
    assert sent["code_verifier"]
    assert "REFRESH" not in repr(tokens) and "ACCESS" not in repr(tokens)


def test_another_sites_answer_is_refused() -> None:
    fake = FakeYouTube()
    signin, asked = started()
    come_back(asked, "state=wrong&code=CODE")
    with pytest.raises(YouTubeError):
        signin.wait(fake.client(), timeout=5)
    assert fake.requests == []


def test_refusing_access_is_said_plainly() -> None:
    signin, asked = started()
    come_back(asked, f"state={asked['state']}&error=access_denied")
    with pytest.raises(YouTubeError, match=r"Access was not allowed in the browser\."):
        signin.wait(FakeYouTube().client(), timeout=5)


@pytest.mark.parametrize("scope", [*SCOPES, ""])
def test_both_permissions_are_needed(scope: str) -> None:
    fake = FakeYouTube()
    fake.token_answer["scope"] = scope
    with pytest.raises(YouTubeError, match="didn't give both permissions"):
        signed_in(fake)


def test_a_sign_in_that_wont_last_is_refused() -> None:
    fake = FakeYouTube()
    del fake.token_answer["refresh_token"]
    with pytest.raises(YouTubeError, match="long-term"):
        signed_in(fake)


def test_cancel_ends_the_wait_and_closes_the_port() -> None:
    signin, asked = started()
    threading.Timer(0.1, signin.cancel).start()
    began = time.monotonic()
    with pytest.raises(YouTubeError, match="cancelled"):
        signin.wait(FakeYouTube().client(), timeout=30)
    assert time.monotonic() - began < 1.5
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(asked["redirect_uri"], timeout=2)


def test_nobody_coming_back_times_out() -> None:
    signin, _ = started()
    with pytest.raises(YouTubeError, match="No answer from the browser"):
        signin.wait(FakeYouTube().client(), timeout=0.1)


def test_the_channel_and_having_none() -> None:
    fake = FakeYouTube()
    found = channel(fake.client(), "ACCESS")
    assert (found.id, found.title) == ("UC1", "Our Church")
    assert fake.requests[0].headers["Authorization"] == "Bearer ACCESS"
    fake.channels = []
    with pytest.raises(YouTubeError, match="has no YouTube channel"):
        channel(fake.client(), "ACCESS")


def connected() -> MemoryVault:
    vault = MemoryVault()
    vault.set(CLIENT_SECRET, "SECRET")
    vault.set(REFRESH_TOKEN, "REFRESH")
    return vault


def test_an_access_token_is_reused_until_just_before_it_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [1000.0]
    monkeypatch.setattr("churchclips.youtube.auth.time.monotonic", lambda: now[0])
    fake = FakeYouTube()
    access = Access(fake.client(), CLIENT, connected())
    assert [access.token(), access.token()] == ["ACCESS-1", "ACCESS-1"]
    now[0] += 3600 - 61
    assert access.token() == "ACCESS-1"
    now[0] += 2
    assert access.token() == "ACCESS-2"
    assert access.token(fresh=True) == "ACCESS-3"


def test_without_a_saved_sign_in_it_says_to_connect() -> None:
    with pytest.raises(YouTubeError, match="Connect"):
        Access(FakeYouTube().client(), CLIENT, MemoryVault()).token()


@pytest.mark.parametrize(
    ("reason", "said"),
    [
        ("quotaExceeded", "limit for today"),
        ("rateLimitExceeded", "limit for today"),
        ("uploadLimitExceeded", "limit for today"),
        ("invalidTitle", "refused the title or description"),
        ("invalidDescription", "refused the title or description"),
        ("youtubeSignupRequired", "has no YouTube channel"),
        ("other", "YouTube said no: Too odd."),
    ],
)
def test_refusals_in_plain_words(reason: str, said: str) -> None:
    fake = FakeYouTube()
    fake.trouble = lambda request: error(403, reason, "Too odd.")
    with pytest.raises(YouTubeError, match=said) as caught:
        channel(fake.client(), "ACCESS")
    assert (caught.value.status, caught.value.reason) == (403, reason)


def test_an_answer_that_isnt_json_and_no_connection() -> None:
    fake = FakeYouTube()
    fake.trouble = lambda request: httpx2.Response(502, text="<html>")
    with pytest.raises(YouTubeError, match="error 502"):
        channel(fake.client(), "ACCESS")

    def dead(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"cannot reach {request.url}")

    fake.trouble = dead
    with pytest.raises(YouTubeError, match="Couldn't reach YouTube") as caught:
        call(fake.client(), "GET", "https://www.googleapis.com/x?upload_id=UPLOAD-KEY")
    assert caught.value.status == 0
    assert "UPLOAD-KEY" not in str(caught.value) and caught.value.__suppress_context__


def test_an_ended_sign_in_says_to_reconnect_and_shows_no_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="churchclips")
    fake = FakeYouTube()

    def ended(request: httpx2.Request) -> httpx2.Response | None:
        if str(request.url) == TOKEN_URL:
            return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "x"})
        return None

    fake.trouble = ended
    with pytest.raises(YouTubeError, match="sign-in has ended") as caught:
        Access(fake.client(), CLIENT, connected()).token()
    with pytest.raises(YouTubeError) as during:
        signed_in(fake)
    for e in (caught.value, during.value):
        for secret in ("SECRET", "REFRESH", "CODE"):
            assert secret not in str(e) + repr(e) + caplog.text
