from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient

from churchclips import updates
from churchclips.core.settings import load_settings
from churchclips.web.app import create_app

RELEASES = [
    {"tag_name": "v0.0.2-alpha", "draft": True, "html_url": "u/draft"},
    {"tag_name": "v0.0.1-alpha", "html_url": "u/a1"},
    {"tag_name": "v0.0.0-alpha", "html_url": "u/a0"},
    {"tag_name": "not-a-version", "html_url": "u/x"},
]


def test_the_newest_published_release_above_this_one() -> None:
    update = updates.newer_release(RELEASES, current="0.0.0-alpha")
    assert update == updates.Update("0.0.1-alpha", "u/a1")  # drafts are never offered
    assert updates.newer_release(RELEASES, current="0.0.1-alpha") is None


def test_test_releases_are_offered_only_to_test_releases() -> None:
    stable = [{"tag_name": "v1.1.0-beta", "html_url": "b"}, {"tag_name": "v1.0.1", "html_url": "s"}]
    assert updates.newer_release(stable, current="1.0.0") == updates.Update("1.0.1", "s")
    assert updates.newer_release(stable, current="1.1.0-alpha") == updates.Update("1.1.0-beta", "b")


class Answer(io.BytesIO):
    def __enter__(self):  # type: ignore[no-untyped-def]
        return self

    def __exit__(self, *a):  # type: ignore[no-untyped-def]
        return False


def test_check_asks_once_a_day_and_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def github(request, timeout):  # type: ignore[no-untyped-def]
        calls.append(request.full_url)
        assert "Authorization" not in request.headers  # nothing about the user is sent
        return Answer(json.dumps(RELEASES).encode())

    monkeypatch.setattr(updates, "__version__", "0.0.0-alpha")
    monkeypatch.setattr(updates.urllib.request, "urlopen", github)
    s = load_settings()
    assert updates.check(s) == updates.Update("0.0.1-alpha", "u/a1")
    assert updates.check(s) == updates.Update("0.0.1-alpha", "u/a1")  # from the day's answer
    assert calls == [
        "https://api.github.com/repos/Leaven-Labs/ChurchClip-Finder/releases?per_page=20"
    ]
    off = s.model_copy(update={"updates": s.updates.model_copy(update={"check": False})})
    assert updates.check(off, force=True) is None and len(calls) == 1


def test_check_without_the_internet_is_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(request, timeout):  # type: ignore[no-untyped-def]
        raise OSError("no network")

    monkeypatch.setattr(updates.urllib.request, "urlopen", offline)
    assert updates.check(load_settings(), force=True) is None


def test_whats_new_and_the_sidebar() -> None:
    app = create_app(load_settings())
    c = TestClient(app, base_url="http://127.0.0.1")
    page = c.get("/whats-new").text
    assert "<h2>0.0.0-alpha</h2>" in page and "<li>" in page
    assert "is out" not in c.get("/").text
    app.state.update = updates.Update("0.0.1-alpha", "https://example.org/r")
    home = c.get("/").text
    assert "Version 0.0.1-alpha is out" in home and 'href="https://example.org/r"' in home
