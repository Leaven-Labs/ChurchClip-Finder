"""The pages for connecting a channel and sending a clip, against a stand-in YouTube."""

from __future__ import annotations

import re
import threading
import time
import urllib.request
from datetime import UTC, date, datetime, timedelta
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from churchclips.core.settings import Settings, load_settings
from churchclips.web.routes.youtube import check_sign_in
from churchclips.youtube.connection import TERMS
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, MemoryVault
from tests.fakes.youtube import FakeYouTube, error
from tests.test_youtube_service import change, sent, set_status
from tests.youtube_fixture import CLIP, Ready, ready

CLIENT = "9.apps.googleusercontent.com"
FORM = {"title": "Grace", "description": "Sundays", "visibility": "private", "kids": "no"}


@pytest.fixture
def clip(settings: Settings, tmp_path: Path) -> Ready:
    return ready(settings, tmp_path)


@pytest.fixture
def web(clip: Ready):  # type: ignore[no-untyped-def]
    yield clip.web()
    if clip.fake.hold:
        clip.fake.hold.set()


def until(true) -> None:  # type: ignore[no-untyped-def]
    for _ in range(500):
        if true():
            return
        time.sleep(0.01)
    raise AssertionError("it never happened")


def mark_in(page: str) -> str:
    found = re.search(r'name="mark" value="([0-9a-f]{64})"', page)
    assert found, page
    return found.group(1)


def review(web: TestClient, clip: Ready, **form: str) -> str:
    return web.post(f"/youtube/clips/{clip.clip_id}/review", data=FORM | form).text


def send(web: TestClient, clip: Ready, mark: str, **form: str) -> str:
    data = FORM | form | {"mark": mark}
    return web.post(f"/youtube/clips/{clip.clip_id}/send", data=data).text


def card(web: TestClient, clip: Ready) -> str:
    return web.get(f"/sermons/{clip.sermon_id}").text


# --- connecting ---------------------------------------------------------------------------


@pytest.fixture
def browser(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A browser in which the person says yes (or what ``answer`` holds)."""
    seen = {"answer": "code=CODE"}

    def opened(address: str) -> bool:
        asked = {k: v[0] for k, v in parse_qs(urlsplit(address).query).items()}
        seen["address"] = address
        if seen["answer"]:
            back = f"{asked['redirect_uri']}/?state={asked['state']}&{seen['answer']}"
            threading.Thread(target=lambda: urllib.request.urlopen(back).read()).start()
        return True

    monkeypatch.setattr("churchclips.web.routes.youtube.webbrowser.open", opened)
    return seen


def connect(web: TestClient, **form: str) -> str:
    """Press Connect and wait for the outcome."""
    data = {"client_id": CLIENT, "client_secret": "GOCSPX-NEW", "agree": "yes"} | form
    page = web.post("/settings/youtube/connect", data=data).text
    found = re.search(r'hx-get="(/jobs/\d+)"', page)
    while found:
        time.sleep(0.02)
        page = web.get(found.group(1)).text
        found = re.search(r'hx-get="(/jobs/\d+)"', page)
    return unescape(page)


def test_connecting_keeps_the_secrets_in_the_keychain_only(
    settings: Settings, browser: dict[str, str], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from churchclips.web.app import create_app

    fake, vault = FakeYouTube(), MemoryVault()
    fake.token_answer["refresh_token"] = "REFRESH-NEW"
    app = create_app(settings, vault=vault, youtube_http=fake.client)
    web = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1))
    assert "Connected to Our Church" in connect(web)
    assert (vault.get(CLIENT_SECRET), vault.get(REFRESH_TOKEN)) == ("GOCSPX-NEW", "REFRESH-NEW")
    page = web.get("/settings/youtube").text
    assert "Our Church" in page
    saved = load_settings(app.state.settings.config_file).youtube
    assert (saved.client_id, saved.channel_id, saved.channel_title) == (CLIENT, "UC1", "Our Church")
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert any(p.suffix == ".db" for p in files) and any(p.suffix == ".toml" for p in files)
    lock = settings.paths.data_dir / "youtube.lock"  # Windows lets no one read it while it is held
    assert lock.stat().st_size == 0
    files.remove(lock)
    for secret in ("GOCSPX-NEW", "REFRESH-NEW", "ACCESS-1"):
        assert secret not in page + caplog.text
        assert not [p for p in files if secret.encode() in p.read_bytes()]


@pytest.mark.parametrize("trouble", ["refused", "google", "config"])
def test_a_failed_connection_leaves_the_one_there_was(
    clip: Ready, web: TestClient, browser: dict[str, str], trouble: str, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    if trouble == "refused":
        browser["answer"] = "error=access_denied"
    elif trouble == "google":
        clip.fake.trouble = lambda request: error(500) if "channels" in request.url.path else None
    else:

        def full(*args: object) -> None:
            raise OSError("No space left")

        monkeypatch.setattr("churchclips.web.routes.youtube.update_config", full)
    page = connect(web)
    assert "Connected to" not in page and "notice no" in page
    assert clip.vault.get(CLIENT_SECRET) == "GOCSPX-SECRET"
    assert clip.vault.get(REFRESH_TOKEN) == "REFRESH-SECRET"
    assert web.app.state.settings.youtube.channel_title == "Our Church"  # type: ignore[attr-defined]


def test_what_connecting_needs(clip: Ready, web: TestClient, browser: dict[str, str]) -> None:
    assert "should end with .apps.googleusercontent.com" in connect(web, client_id="123")
    assert "address" not in browser
    # connecting again can use the secret that is saved
    assert "Connected to" in connect(
        web, client_id=clip.settings.youtube.client_id, client_secret=""
    )
    clip.vault.remove(CLIENT_SECRET)
    assert "Paste the client secret" in connect(web, client_secret="")


def test_no_keychain_means_no_connection(
    clip: Ready, web: TestClient, browser: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(clip.vault, "available", lambda: "This computer has no keychain.")
    assert "This computer has no keychain." in connect(web)
    assert "address" not in browser


def test_connecting_again_drops_the_earlier_try(web: TestClient, browser: dict[str, str]) -> None:
    browser["answer"] = ""
    data = {"client_id": CLIENT, "client_secret": "GOCSPX-NEW", "agree": "yes"}
    first = web.post("/settings/youtube/connect", data=data).text
    browser["answer"] = "code=CODE"
    assert "Connected to Our Church" in connect(web)
    job = re.search(r"/jobs/(\d+)", first)
    assert job
    until(lambda: web.app.state.jobs.get(int(job.group(1))).status == "failed")  # type: ignore[attr-defined]


def test_disconnect_ends_access_and_forgets_what_youtube_said(clip: Ready, web: TestClient) -> None:
    send(web, clip, mark_in(review(web, clip)))
    until(lambda: clip.row(1).status == "sent")
    page = web.post("/settings/youtube/disconnect").text
    assert clip.fake.revoked == ["REFRESH-SECRET"]
    assert clip.vault.get(CLIENT_SECRET) is None and clip.vault.get(REFRESH_TOKEN) is None
    youtube = web.app.state.settings.youtube  # type: ignore[attr-defined]
    assert (youtube.channel_id, youtube.channel_title) == ("", "")
    assert youtube.client_id == clip.settings.youtube.client_id
    assert "Sign in with Google" in page
    row = clip.row(1)
    assert (row.video_id, row.channel_id, row.channel_title) == (None, "", "")
    assert (row.status, row.title) == ("sent", "Grace")  # what the person typed stays
    left = card(web, clip)
    assert "Sent to YouTube" in left and "watch?v=" not in left


def test_disconnect_when_google_already_ended_it(clip: Ready, web: TestClient) -> None:
    clip.fake.trouble = lambda r: (
        httpx2.Response(400, json={"error": "invalid_token"}) if "revoke" in str(r.url) else None
    )
    assert "Disconnected" in web.post("/settings/youtube/disconnect").text
    assert clip.vault.get(REFRESH_TOKEN) is None


def test_disconnect_that_cant_reach_google_changes_nothing(clip: Ready, web: TestClient) -> None:
    def gone(request: httpx2.Request) -> None:
        raise httpx2.ConnectError("gone")

    clip.fake.trouble = gone
    page = web.post("/settings/youtube/disconnect").text
    assert "Nothing was disconnected" in page
    assert clip.vault.get(REFRESH_TOKEN) == "REFRESH-SECRET"
    assert web.app.state.settings.youtube.channel_id == "UC1"  # type: ignore[attr-defined]


def test_connecting_needs_agreement(clip: Ready, web: TestClient, browser: dict[str, str]) -> None:
    page = connect(web, agree="")
    assert "agree" in page and "address" not in browser
    connect(web)
    assert web.app.state.settings.youtube.agreed == TERMS  # type: ignore[attr-defined]


def test_nothing_works_until_the_current_terms_are_agreed_to(clip: Ready) -> None:
    youtube = clip.settings.youtube.model_copy(update={"agreed": "2020-01-01"})
    clip.settings = clip.settings.model_copy(update={"youtube": youtube})
    web = clip.web()
    assert "privacy" in review(web, clip) and "privacy" in send(web, clip, "0" * 64)
    assert "privacy" in web.get("/youtube/results/numbers").text
    assert clip.fake.requests == []
    assert "I agree" in web.get("/settings/youtube").text
    web.post("/settings/youtube/agree", data={"agree": "yes"})
    assert mark_in(review(web, clip))


def test_the_privacy_page(web: TestClient) -> None:
    assert 'href="/privacy"' in web.get("/sermons").text
    assert 'href="/privacy"' in web.get("/settings/youtube").text
    page = web.get("/privacy").text
    for link in (
        "https://www.youtube.com/t/terms",
        "http://www.google.com/policies/privacy",
        "https://security.google.com/settings/security/permissions",
    ):
        assert f'href="{link}"' in page
    assert "YouTube API Services" in page


def test_the_website_has_the_same_privacy_page(web: TestClient) -> None:
    """Google is given the website's copy, so it must say what the app says, date included."""

    def words(html: str) -> str:
        return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())

    docs = Path(__file__).parents[1] / "docs"
    public = (docs / "privacy.html").read_text(encoding="utf-8")
    inside = web.get("/privacy").text.split('<div class="card prose">')[1].split("</div>")[0]
    assert words(public.split("<article>")[1].split("</article>")[0]) == words(inside)
    assert 'id="terms"' in public
    assert 'href="privacy.html"' in (docs / "index.html").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("days", "answer", "kept"),
    [(40, "invalid_grant", False), (20, "invalid_grant", True), (40, "", True)],
)
def test_data_goes_thirty_days_after_the_sign_in_last_worked(
    clip: Ready, days: int, answer: str, kept: bool
) -> None:
    today = date(2027, 3, 1)
    youtube = clip.settings.youtube.model_copy(
        update={"checked": (today - timedelta(days=days)).isoformat()}
    )
    clip.settings = clip.settings.model_copy(update={"youtube": youtube})
    if answer:
        clip.fake.trouble = lambda r: httpx2.Response(400, json={"error": answer})
    web = clip.web()
    check_sign_in(web.app, today)  # type: ignore[arg-type]
    now = web.app.state.settings.youtube  # type: ignore[attr-defined]
    assert (now.channel_id == "UC1") is kept
    assert (clip.vault.get(REFRESH_TOKEN) is not None) is kept
    if not answer:
        assert now.checked == today.isoformat()


def test_the_weekly_check_drops_videos_it_can_no_longer_ask_about(clip: Ready) -> None:
    from tests.test_youtube_results_page import add, stats

    clip.fake.stats = {"HERE": stats("private")}
    add(clip, "HERE", "Still there")
    add(clip, "GONE", "Deleted on YouTube")
    add(clip, "NEW", "Sent just now", finished_at=datetime.now(UTC))
    month_ago = datetime.now(UTC) - timedelta(days=32)
    add(clip, "OLD", "Earlier channel", channel_id="UC9", finished_at=month_ago)
    clip.fake.channels = [{"id": "UC1", "snippet": {"title": "Our New Name"}}]
    add(clip, "RECENT", "Earlier channel, lately", channel_id="UC9", finished_at=datetime.now(UTC))
    web = clip.web()
    check_sign_in(web.app, date.today())  # type: ignore[arg-type]
    assert web.app.state.settings.youtube.channel_title == "Our New Name"  # type: ignore[attr-defined]
    kept = [clip.row(i).video_id for i in range(1, 6)]
    assert kept == ["HERE", None, "NEW", None, "RECENT"]
    assert clip.row(4).channel_title == "" and clip.row(2).status == "sent"


def test_a_check_leaves_a_channel_connected_meanwhile_alone(clip: Ready) -> None:
    youtube = clip.settings.youtube.model_copy(update={"checked": "2026-01-01"})
    clip.settings = clip.settings.model_copy(update={"youtube": youtube})
    web = clip.web()
    state = web.app.state  # type: ignore[attr-defined]

    def ended(request: httpx2.Request) -> httpx2.Response:
        again = youtube.model_copy(update={"checked": "2027-03-01"})  # connected again
        state.settings = state.settings.model_copy(update={"youtube": again})
        return httpx2.Response(400, json={"error": "invalid_grant"})

    clip.fake.trouble = ended
    check_sign_in(web.app, date(2027, 3, 1))  # type: ignore[arg-type]
    assert clip.vault.get(REFRESH_TOKEN) == "REFRESH-SECRET"
    assert state.settings.youtube.channel_id == "UC1"


def test_a_check_youtube_cant_answer_drops_nothing(clip: Ready) -> None:
    from tests.test_youtube_results_page import add

    add(clip, "A", "Grace")
    clip.fake.trouble = lambda r: error(500) if "/v3/videos" in r.url.path else None
    check_sign_in(clip.web().app, date.today())  # type: ignore[arg-type]
    assert clip.row(1).video_id == "A"


def test_no_connection_never_deletes_anything(clip: Ready) -> None:
    def gone(request: httpx2.Request) -> None:
        raise httpx2.ConnectError("gone")

    clip.fake.trouble = gone
    youtube = clip.settings.youtube.model_copy(update={"checked": "2020-01-01"})
    clip.settings = clip.settings.model_copy(update={"youtube": youtube})
    web = clip.web()
    check_sign_in(web.app, date(2027, 3, 1))  # type: ignore[arg-type]
    assert web.app.state.settings.youtube.channel_id == "UC1"  # type: ignore[attr-defined]


def test_other_computers_dont_see_the_channel(clip: Ready) -> None:
    here = clip.web()
    send(here, clip, mark_in(review(here, clip)))
    until(lambda: clip.row(1).status == "sent")
    away = clip.web(client=("192.168.1.20", 50000))
    for page in ("/settings/youtube", f"/sermons/{clip.sermon_id}", "/youtube/results"):
        text = away.get(page).text
        assert "Our Church" not in text and "watch?v=" not in text and "youtu.be" not in text
    assert "Our Church" not in away.get("/youtube/uploads/1").text
    assert "Do this on the computer that runs" in away.get("/settings/youtube").text
    assert away.get("/youtube/results/numbers").status_code == 403
    assert away.get(f"/youtube/clips/{clip.clip_id}/form").status_code == 403


def test_no_changing_the_connection_during_an_upload(
    clip: Ready, web: TestClient, browser: dict[str, str]
) -> None:
    clip.fake.hold = threading.Event()
    send(web, clip, mark_in(review(web, clip)))
    until(lambda: clip.fake.uploading == 1)
    assert "Wait for the YouTube upload" in web.post("/settings/youtube/disconnect").text
    assert "Wait for the YouTube upload" in connect(web)
    assert clip.vault.get(REFRESH_TOKEN) == "REFRESH-SECRET" and "address" not in browser


def test_the_guide(settings: Settings) -> None:
    from churchclips.web.app import create_app

    app = create_app(settings, vault=MemoryVault())
    page = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1)).get(
        "/settings/youtube"
    )
    text = " ".join(unescape(re.sub(r"<[^>]+>", "", page.text)).split())
    assert page.text.count('class="step"') == 7
    assert (
        "You're in control. Nothing is sent to YouTube until you confirm it, one video at a time."
    ) in text
    assert "Stream Scheduler's project" in text and "Use the same Google project" not in text
    assert "7 days" in text and "15 minutes" in text and "Desktop app" in text


def test_the_usual_description(clip: Ready, web: TestClient) -> None:
    page = web.post("/settings/youtube/description", data={"description": "Sundays\r\nat 9 & 11"})
    assert "Saved" in page.text
    assert web.app.state.settings.youtube.description == "Sundays\nat 9 & 11"  # type: ignore[attr-defined]
    assert "Sundays\nat 9 &amp; 11" in web.get(f"/youtube/clips/{clip.clip_id}/form").text
    for bad in ("a < b", "x" * 5001):
        page = web.post("/settings/youtube/description", data={"description": bad})
        assert "notice no" in page.text
    assert web.app.state.settings.youtube.description == "Sundays\nat 9 & 11"  # type: ignore[attr-defined]


# --- the button ---------------------------------------------------------------------------

BUTTON = "Send to YouTube</button>"


def test_the_button_is_there_only_when_it_can_be_sent(clip: Ready, web: TestClient) -> None:
    assert BUTTON in card(web, clip)
    change(clip, title_override="Another")
    page = card(web, clip)
    assert BUTTON not in page and "Make it again to send it to YouTube" in page
    change(clip, title_override=None, made_from=None)
    assert BUTTON not in card(web, clip)
    change(clip, status="proposed")
    assert BUTTON not in card(web, clip)


def test_without_a_channel_it_leads_to_settings(clip: Ready, settings: Settings) -> None:
    clip.settings = settings
    page = card(clip.web(), clip)
    assert BUTTON not in page and 'href="/settings/youtube"' in page


def test_the_button_follows_the_clip_without_a_reload(clip: Ready, web: TestClient) -> None:
    strip = web.get(f"/youtube/clips/{clip.clip_id}")
    assert BUTTON in strip.text and "clipfile from:body" in strip.text
    framed = web.post(f"/candidates/{clip.clip_id}/framing", data={"zoom": "1.5"})
    assert framed.headers["HX-Trigger"] == "clipfile"
    assert BUTTON not in web.get(f"/youtube/clips/{clip.clip_id}").text


# --- the form and the review --------------------------------------------------------------


def test_the_form_starts_safe(clip: Ready, web: TestClient) -> None:
    page = web.get(f"/youtube/clips/{clip.clip_id}/form").text
    assert 'value="The lighthouse keeper"' in page and "Our Church" in page
    assert re.search(r'name="visibility" value="private" checked', page)
    assert page.count("checked") == 1  # so neither answer about kids


def test_the_last_answer_about_kids_is_remembered(clip: Ready, web: TestClient) -> None:
    send(web, clip, mark_in(review(web, clip, kids="no")))
    page = web.get(f"/youtube/clips/{clip.clip_id}/form").text
    assert re.search(r'name="kids" value="no" checked', page)
    config = load_settings(web.app.state.settings.config_file)  # type: ignore[attr-defined]
    assert config.youtube.made_for_kids is False


def test_the_review_says_what_will_happen_and_sends_nothing(clip: Ready, web: TestClient) -> None:
    page = unescape(review(web, clip, visibility="scheduled", date="2027-01-05", time="12:00"))
    zone = datetime(2027, 1, 5, 12).astimezone().tzname()
    assert "Our Church" in page and "Grace" in page
    assert f"It goes public on Tuesday, January 5, 2027 at 12:00 PM {zone}." in page
    assert "right away" in review(web, clip, visibility="public")
    assert clip.fake.requests == []


def test_what_was_typed_stays_after_a_refusal_and_back(clip: Ready, web: TestClient) -> None:
    page = review(web, clip, title="My title", kids="")
    assert "Say whether it is made for kids" in page and 'value="My title"' in page
    page = review(web, clip, title="My title", description="Mine", back="1")
    assert 'value="My title"' in page and "\nMine</textarea>" in page and 'name="mark"' not in page


@pytest.mark.parametrize("mark", ["", "0" * 64])
def test_nothing_goes_without_the_review(clip: Ready, web: TestClient, mark: str) -> None:
    page = send(web, clip, mark)
    assert "Something changed since you reviewed this" in page
    assert clip.fake.requests == []
    assert "Sent" in finish(web, send(web, clip, mark_in(page)))


def test_a_change_after_the_review_shows_it_again(clip: Ready, web: TestClient) -> None:
    mark = mark_in(review(web, clip))
    page = send(web, clip, mark, title="Swapped")
    assert "Something changed since you reviewed this" in page and "Swapped" in page
    assert clip.fake.requests == []


def finish(web: TestClient, page: str) -> str:
    found = re.search(r'hx-get="(/youtube/uploads/\d+)"', page)
    while found:
        time.sleep(0.02)
        page = web.get(found.group(1)).text
        found = re.search(r'hx-get="(/youtube/uploads/\d+)"', page)
    return page


def test_a_clip_goes_as_typed(clip: Ready, web: TestClient) -> None:
    title = 'Grace & "Peace" 🎉'
    page = review(web, clip, title=title)
    assert "Grace &amp; &#34;Peace&#34; 🎉" in page
    done = finish(web, send(web, clip, mark_in(page), title=title))
    assert clip.fake.sessions[0]["snippet"]["title"] == title
    assert clip.fake.videos == [CLIP]
    assert 'href="https://www.youtube.com/watch?v=VIDEO1"' in done
    assert 'href="https://studio.youtube.com/video/VIDEO1/edit"' in done
    assert "VIDEO1" in card(web, clip)  # still there after a reload


def test_a_scheduled_clip(clip: Ready, web: TestClient) -> None:
    day = (datetime.now() + timedelta(days=30)).date().isoformat()
    when = {"visibility": "scheduled", "date": day, "time": "12:00"}
    done = finish(web, send(web, clip, mark_in(review(web, clip, **when)), **when))
    status = clip.fake.sessions[0]["status"]
    assert status["privacyStatus"] == "private" and status["publishAt"].endswith("Z")
    assert "Goes public" in done and "12:00 PM" in done


def test_another_copy_must_be_asked_for(clip: Ready, web: TestClient) -> None:
    finish(web, send(web, clip, mark_in(review(web, clip))))
    page = review(web, clip)
    assert "You sent this before" in page and "VIDEO1" in page and "Send another copy" in page
    again = send(web, clip, mark_in(page))
    assert "You sent this before" in again and len(clip.fake.sessions) == 1
    finish(web, send(web, clip, mark_in(page), again="yes"))
    assert len(clip.fake.sessions) == 2


def test_progress_and_cancel(clip: Ready, web: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("churchclips.youtube.upload.PIECE", 500)
    clip.fake.hold = threading.Event()
    page = send(web, clip, mark_in(review(web, clip)))
    until(lambda: clip.fake.uploading == 1)
    found = re.search(r"/youtube/uploads/(\d+)", page)
    assert found
    page = web.get(found.group(0)).text
    assert "Cancel" in page and 'role="progressbar"' in page
    assert BUTTON not in web.get(f"/youtube/clips/{clip.clip_id}").text
    web.post(found.group(0) + "/cancel")
    clip.fake.hold.set()
    assert "Cancelled" in finish(web, web.get(found.group(0)).text)
    assert clip.fake.videos == []


def test_what_an_upload_says_when_it_ends_badly(clip: Ready, web: TestClient) -> None:
    clip.fake.trouble = lambda r: error(403, "quotaExceeded") if "/upload/" in r.url.path else None
    assert "limit for today" in unescape(finish(web, send(web, clip, mark_in(review(web, clip)))))
    row = sent(clip)
    set_status(clip, row.id, "unfinished")
    assert "https://studio.youtube.com" in web.get(f"/youtube/uploads/{row.id}").text


def test_a_clip_being_made_waits(clip: Ready, web: TestClient) -> None:
    mark = mark_in(review(web, clip))
    release = threading.Event()
    for key in (str(clip.clip_id), f"sermon-{clip.sermon_id}"):
        release.clear()
        job = web.app.state.jobs.start("vertical", key, lambda job: release.wait(10))  # type: ignore[attr-defined]
        assert "Wait until the clip is made" in send(web, clip, mark)
        release.set()
        until(lambda job=job: job.status != "running")  # type: ignore[misc]
    assert clip.fake.requests == []


def test_a_clip_that_is_gone(web: TestClient) -> None:
    for answer in (
        web.get("/youtube/clips/999"),
        web.get("/youtube/clips/999/form"),
        web.post("/youtube/clips/999/review", data=FORM),
        web.post("/youtube/clips/999/send", data=FORM),
        web.get("/youtube/uploads/999"),
        web.post("/youtube/uploads/999/cancel"),
    ):
        assert answer.status_code == 404


# --- only from this computer --------------------------------------------------------------


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_only_this_computer_can_connect_or_send(clip: Ready, host: str) -> None:
    network = clip.settings.web.model_copy(update={"host": host})
    clip.settings = clip.settings.model_copy(update={"web": network})
    web = clip.web(client=("192.168.1.20", 50000))
    mark = "0" * 64
    for path in (
        "/settings/youtube/connect",
        "/settings/youtube/disconnect",
        "/settings/youtube/description",
        f"/youtube/clips/{clip.clip_id}/review",
        f"/youtube/clips/{clip.clip_id}/send",
        "/youtube/uploads/1/cancel",
    ):
        answer = web.post(path, data=FORM | {"mark": mark, "client_id": CLIENT})
        assert answer.status_code == 403, path
        assert answer.json()["detail"] == ("Do this on the computer that runs ChurchClips Finder.")
    assert clip.vault.get(REFRESH_TOKEN) == "REFRESH-SECRET"
    assert BUTTON not in card(web, clip)
    for address in ("::1", "::ffff:127.0.0.1", "127.0.0.1"):
        here = clip.web(client=(address, 50000))
        assert "Our Church" in review(here, clip)


def test_every_page_of_it_works_with_nothing_connected(settings: Settings) -> None:
    from churchclips.web.app import create_app

    app = create_app(settings, vault=MemoryVault())
    web = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 1))
    page = web.get("/settings").text
    assert page.count('href="/settings/youtube"') == 2  # the tab and the sidebar


def test_the_box_is_filled_and_never_replaced(clip: Ready, web: TestClient) -> None:
    """htmx passes hx-swap down from the elements around it, so each request says its own."""
    form = web.get(f"/youtube/clips/{clip.clip_id}/form").text
    strip = web.get(f"/youtube/clips/{clip.clip_id}").text
    for page in (strip, form, review(web, clip)):
        tags = [t for t in re.findall(r"<[^>]+>", page) if 'hx-target="#ytbox-' in t]
        assert tags
        assert all('hx-swap="innerHTML"' in t for t in tags)


def test_no_page_says_video_never_leaves() -> None:
    root = Path(__file__).parents[1]
    site = (root / "docs" / "index.html").read_text(encoding="utf-8")
    pages = {
        p.name: p.read_text(encoding="utf-8")
        for p in (root / "src" / "churchclips" / "web" / "templates").rglob("*.html")
    }
    pages |= {"site": site, "readme": (root / "README.md").read_text(encoding="utf-8")}
    for name, text in pages.items():
        for old in (
            "never leaves your computer",
            "never leaves this computer",
            "sound and video never leave",
            "Exports stay on this computer",
            "Nothing is posted anywhere",
            "Only the transcript's text is ever sent anywhere",
        ):
            assert old not in " ".join(text.split()), (name, old)
    for page, new in (
        ("site", "No account with us. You're in control of your videos and data: they stay on "
         "your computer unless you choose to send them."),
        ("site", "You choose every clip, and decide where and when it goes. Send it to your own "
         "YouTube channel now, schedule it, or keep it on your computer."),
        ("models.html", "You're in control of your videos: finding clips never sends them "
         "anywhere."),
        ("export_panel.html", "Exports are saved on this computer. You decide where they go."),
        ("youtube.html", "You're in control. Nothing is sent to YouTube until you confirm it, "
         "one video at a time."),
    ):  # fmt: skip
        assert new in pages[page]


# --- from the final review ------------------------------------------------------------------


def test_another_host_name_cant_send_even_on_an_open_network(clip: Ready) -> None:
    """A web page whose name is made to point at this computer (DNS rebinding)."""
    network = clip.settings.web.model_copy(update={"host": "0.0.0.0"})
    clip.settings = clip.settings.model_copy(update={"web": network})
    web = TestClient(
        clip.web().app,
        base_url="http://evil.example:8000",
        client=("127.0.0.1", 5),
        headers={"origin": "http://evil.example:8000"},
    )
    answer = web.post(f"/youtube/clips/{clip.clip_id}/review", data=FORM)
    assert answer.status_code == 403
    assert web.post("/settings/youtube/disconnect").status_code == 403
    assert BUTTON not in card(web, clip)


def test_a_second_copy_of_the_app_leaves_the_first_ones_upload_alone(
    clip: Ready, web: TestClient, browser: dict[str, str]
) -> None:
    clip.fake.hold = threading.Event()
    page = send(web, clip, mark_in(review(web, clip)))
    until(lambda: clip.fake.uploading == 1)
    row = int(re.search(r"/youtube/uploads/(\d+)", page).group(1))  # type: ignore[union-attr]
    other = clip.web()
    assert clip.row(row).status == "sending"
    said = "Another copy of ChurchClips Finder is open"
    assert said in send(other, clip, mark_in(review(web, clip)), again="yes")
    assert said in other.post("/settings/youtube/disconnect").text
    assert said in connect(other)
    clip.fake.hold.set()
    until(lambda: clip.row(row).status == "sent")
    assert len(clip.fake.sessions) == 1


@pytest.mark.parametrize("change_it", ["reject", "undo", "nudge"])
def test_an_upload_stays_in_view_when_the_clip_is_changed(
    clip: Ready, web: TestClient, change_it: str
) -> None:
    clip.fake.hold = threading.Event()
    page = send(web, clip, mark_in(review(web, clip)))
    until(lambda: clip.fake.uploading == 1)
    found = re.search(r'hx-get="(/youtube/uploads/\d+)"', page)
    assert found
    if change_it == "nudge":
        data = {"edge": "end", "delta": "-1"}
        answer = web.post(f"/candidates/{clip.clip_id}/nudge", data=data)
    else:
        data = {"action": change_it, "reason": "other", "note": "A mistake"}
        answer = web.post(f"/candidates/{clip.clip_id}/decide", data=data)
    assert found.group(1) in answer.text and found.group(1) in card(web, clip)


def test_removing_says_the_video_stays_on_youtube() -> None:
    templates = Path(__file__).parents[1] / "src" / "churchclips" / "web" / "templates"
    for name in ("sermons.html", "partials/candidate.html"):
        asked = re.findall(r'hx-confirm="Remove[^"]*"', (templates / name).read_text("utf-8"))
        assert asked and all("stays on YouTube" in a or "stay on YouTube" in a for a in asked)


ANALYTICS = "https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com"


def test_the_guide_turns_on_analytics_too(settings: Settings, web: TestClient) -> None:
    from churchclips.web.app import create_app

    new = TestClient(create_app(settings, vault=MemoryVault()), base_url="http://127.0.0.1")
    page = new.get("/settings/youtube").text
    assert page.count(ANALYTICS) == 1 and "See first-week views" not in page
    assert "your channel's name, your videos and their numbers" in unescape(page)
    connected = unescape(web.get("/settings/youtube").text)
    assert "See first-week views" in connected and "You don't need to connect again" in connected


def test_youtubes_logo_is_only_where_youtube_is(clip: Ready, web: TestClient) -> None:
    """Beside YouTube's part of the app and linking there, by its branding guidelines, and
    never beside the app's own name."""
    logo = re.compile(
        r'<a class="ytlogo" href="https://www\.youtube\.com"[^>]*>.*?alt="YouTube".*?</a>', re.S
    )
    form = web.get(f"/youtube/clips/{clip.clip_id}/form").text
    with_it = [form, review(web, clip), web.get("/settings/youtube").text]
    with_it += [card(web, clip)]  # the full sermon's card
    assert [len(logo.findall(page)) for page in with_it] == [1, 1, 1, 1]
    for page in ("/", "/sermons", "/settings", "/privacy", "/whats-new"):
        assert "ytlogo" not in web.get(page).text
    for name in re.findall(r"/static/(youtube-logo[^\"?]+)", form):
        assert web.get(f"/static/{name}").headers["content-type"] == "image/png"
