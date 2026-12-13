from __future__ import annotations

from fastapi.testclient import TestClient

from churchclips import __version__
from churchclips.core.settings import Settings
from churchclips.web.app import create_app


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


def test_health(settings: Settings) -> None:
    response = client(settings).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_index_loads_htmx_from_local_static(settings: Settings) -> None:
    c = client(settings)
    page = c.get("/")
    assert page.status_code == 200
    assert "/static/htmx.min.js" in page.text
    assert 'hx-get="/partials/status"' in page.text
    assert c.get("/static/htmx.min.js").status_code == 200


def test_status_partial(settings: Settings) -> None:
    fragment = client(settings).get("/partials/status")
    assert fragment.status_code == 200
    assert "anthropic" in fragment.text
    assert "<html" not in fragment.text
