# Send to YouTube Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person connects their YouTube channel, then sends a finished clip or the full sermon from the app, now or with a release time, after confirming exactly what will go out.

**Architecture:** A new `churchclips/youtube/` package: keychain, sign-in, resumable upload, and a service that owns the rules and the `uploads` table. One worker thread sends one video at a time from an in-memory queue; the page polls the row. The web routes only show forms and call the service, so every block is enforced on the server.

**Tech Stack:** Python 3.12, httpx2 (already used), keyring 25.7+ (new), SQLAlchemy, Alembic, FastAPI, Jinja2, HTMX, pytest.

**Spec:** `specs/2026-12-23-youtube-upload-design.md`

**Sources to adapt** (MIT, same author; say so in each module's docstring): `youtube.py` (`SignIn`, `access_token`, `channel`), `vault.py`, `wizards.py` lines 240–350 (guide text) in https://github.com/Leaven-Labs/Stream-Scheduler.

## Global Constraints

- CLAUDE.md applies, with rules 4 and 7 reworded in Task 7 exactly as the spec says.
- Nothing is sent without a confirmation of that one video. No retry ever starts a second upload.
- Every upload request states `privacyStatus`. A scheduled one is `private` with `publishAt` in UTC.
- Permissions: exactly `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.
- Client secret and refresh token: keychain only, service name `ChurchClips Finder`. Access tokens and upload addresses: memory only. None of them in the database, config, logs, errors or pages.
- Disconnect never calls Google's revoke address.
- Title 1–100 characters, description 0–5,000, neither with `<` or `>`. Release time at least 15 minutes ahead. Pieces of 8 MiB. Give up after 10 minutes without progress.
- Connecting and sending work only from this computer (loopback client address), because `serve` can be opened to a network and has no sign-in of its own.
- No network and no real keychain in tests: `httpx2.MockTransport` and `MemoryVault`.
- Page text is plain English, works at 375px wide, in light and dark. No JS build step.
- Before each commit: `uv run ruff check . && uv run ruff format --check .` and that task's tests. Before each push: the whole `uv run pytest`.

## Review Focus

1. A double click on **Send it**, or two tabs: one upload, and the second says it is already being sent (Task 4).
2. The computer sleeps mid-upload and the access token expires: it gets a new token and carries on (Task 3).
3. Clip nudged, re-captioned or unapproved while waiting its turn: not sent, with the reason (Task 4).
4. A release time inside the skipped hour when clocks change: refused with "That time doesn't exist that day" (Task 4).
5. A title with emoji or `&` and quotes: shown safely on the page and sent unchanged (Task 5).

## Files

| File | Job |
|---|---|
| `youtube/vault.py` | the system keychain; `MemoryVault` for tests |
| `youtube/api.py` | one request helper, `YouTubeError`, plain messages |
| `youtube/auth.py` | sign-in, access tokens, channel |
| `youtube/upload.py` | details, their checks, resumable upload, thumbnail |
| `youtube/service.py` | what may be sent, confirmation mark, records |
| `youtube/sender.py` | the one-at-a-time worker |
| `core/settings.py` | `YouTubeSettings` |
| `core/models.py`, `core/migrations/versions/0012_uploads.py` | `UploadRow` |
| `web/routes/youtube.py` | settings page, review, send, status, cancel |
| `web/templates/youtube.html`, `web/templates/partials/youtube_{form,review,status}.html` | pages |
| `vertical/service.py` | `made_file` moved here from the route, without `request` |

Paths are under `src/churchclips/` unless they start with `tests/`, `packaging/` or `docs/`.

---

# Pull request 1: connect a channel, send clips

### Task 1: Keychain, settings and the uploads table

**Files:** Create `youtube/__init__.py`, `youtube/vault.py`, migration `0012_uploads.py`, `tests/test_youtube_vault.py`. Modify `core/settings.py`, `core/models.py`, `core/log.py`, `desktop.py`, `pyproject.toml`, `uv.lock`, `churchclips.example.toml`, `tests/test_database.py`, `tests/conftest.py`.

**Interfaces, produced:**

```python
# youtube/vault.py
CLIENT_SECRET = "youtube:client_secret"
REFRESH_TOKEN = "youtube:refresh_token"
class VaultError(Exception): ...
class Vault:
    def available(self) -> str: ...            # "" when usable, else why not
    def where(self) -> str: ...
    def set(self, name: str, value: str) -> None: ...
    def get(self, name: str) -> str | None: ...  # None when never saved
    def remove(self, name: str) -> None: ...
class MemoryVault(Vault): ...

# core/settings.py, as Settings.youtube
class YouTubeSettings(_Section):
    client_id: str = ""
    channel_id: str = ""
    channel_title: str = ""
    description: str = ""                       # the usual description, max 5000
    made_for_kids: bool | None = None           # the last answer; None before the first

# core/models.py, table "uploads", sqlite_autoincrement
class UploadRow(Base):
    id: int; kind: str                          # "clip" | "sermon"
    sermon_id: int                              # FK sermons.id, ondelete CASCADE
    candidate_id: int | None                    # FK candidates.id, ondelete CASCADE
    channel_id: str; channel_title: str
    title: str; description: str
    visibility: str                             # private | unlisted | public | scheduled
    publish_at: datetime | None                 # UTC
    made_for_kids: bool
    file_name: str; file_size: int; file_mtime_ns: int   # BigInteger
    fingerprint: str | None                     # clips only
    status: str                                 # waiting | sending | sent | failed | cancelled | unfinished
    video_id: str | None; message: str | None
    created_at: datetime; finished_at: datetime | None

# core/log.py
def quiet_libraries() -> None                   # the existing _QUIET loop, now its own function
```

- [ ] Write failing tests:
  - `test_a_plaintext_or_missing_keychain_is_refused`: patch `keyring.get_keyring` with keyring's `fail.Keyring()` and with a class named `PlaintextKeyring`; `available()` is non-empty and `set` raises `VaultError` for both.
  - `test_keychain_errors_dont_carry_the_value`: a backend raising `RuntimeError("s3cret")`; `"s3cret" not in str(exc)` and `exc.__cause__ is None`.
  - `test_the_config_file_still_refuses_a_youtube_secret`: `{"youtube": {"client_secret": "x"}}` raises `SettingsError`.
  - `test_the_app_log_never_shows_web_addresses`: after `quiet_libraries()`, `logging.getLogger("httpx2").getEffectiveLevel() == logging.WARNING`; and `desktop.main` (with `run` patched) calls it.
  - Migration: 0011 → 0012 → 0011 keeps every existing row; removing a clip or sermon removes its upload rows; an id is not reused.
- [ ] Run `uv run pytest tests/test_youtube_vault.py tests/test_database.py -q`; expect failures for the missing module and table.
- [ ] Add `keyring>=25.7` with `uv add`. Implement. `desktop.main` calls `quiet_libraries()` right after `basicConfig`: today it does not, so httpx2 would log each upload address there. In `tests/conftest.py`, the autouse fixture replaces `keyring.get_keyring` with one that raises, so no test can reach a real keychain. Update the expected head to `0012`.
- [ ] Run the same tests; expect PASS. Commit: "Keychain, settings and a table for YouTube uploads".

### Task 2: Sign in

**Files:** Create `youtube/api.py`, `youtube/auth.py`, `tests/test_youtube_auth.py`, `tests/fakes/youtube.py`.

**Interfaces, produced:**

```python
# youtube/api.py
class YouTubeError(Exception):                  # str(exc) is a plain sentence for the page
    status: int; reason: str                    # 0 and "" when there was no answer
def call(http: httpx2.Client, method: str, url: str, *, token: str | None = None,
         **kwargs) -> httpx2.Response           # raises YouTubeError "from None" on >= 400 or no connection

# youtube/auth.py
SCOPES: tuple[str, str]
class SignIn:
    def __init__(self, client_id: str, client_secret: str) -> None: ...
    def start(self) -> str: ...                 # the address to open; listener on 127.0.0.1
    def wait(self, http: httpx2.Client, timeout: float = 300) -> Tokens: ...
    def cancel(self) -> None: ...
@dataclass(frozen=True)
class Tokens: refresh_token: str; access_token: str
@dataclass(frozen=True)
class Channel: id: str; title: str
def channel(http: httpx2.Client, token: str) -> Channel
class Access:                                   # keeps the token in memory, thread-safe
    def __init__(self, http: httpx2.Client, client_id: str, vault: Vault) -> None: ...
    def token(self, *, fresh: bool = False) -> str: ...
```

Messages in `api.py`, by `reason`:

| reason | message |
|---|---|
| `invalid_grant` | "Your YouTube sign-in has ended. Reconnect it in Settings → YouTube." |
| `quotaExceeded`, `rateLimitExceeded`, `uploadLimitExceeded` | "YouTube's upload limit for today has been reached. Try again tomorrow." |
| `invalidTitle`, `invalidDescription` | "YouTube refused the title or description. Change it and try again." |
| `youtubeSignupRequired` or an empty channel list | "This Google account has no YouTube channel. Create one at youtube.com first." |
| no connection | "Couldn't reach YouTube. Check the internet connection." |
| anything else | "YouTube said no: " + its own message, or "error N" |

- [ ] Write failing tests, with `tests/fakes/youtube.py` providing `FakeYouTube` (an `httpx2.MockTransport` handler that records requests and can be told to fail):
  - The address has both scopes and no other, `code_challenge_method=S256`, `access_type=offline`, `prompt=consent`, a `127.0.0.1` redirect.
  - A wrong `state` is refused and no token request is made. `error=access_denied` says "Access was not allowed in the browser."
  - A token answer whose `scope` lacks either permission raises "Google didn't give both permissions. Sign in again and tick every box."
  - No `refresh_token` in the answer raises. `cancel()` ends `wait` within a second and closes the port.
  - `Access.token()` asks once and reuses the token until 60 seconds before it expires; `fresh=True` asks again.
  - For every error path, neither the secret, code nor token is in `str(exc)`, `repr(exc)` or `caplog.text`.
- [ ] Run `uv run pytest tests/test_youtube_auth.py -q`; expect FAIL. Implement by adapting `SignIn`. Run; expect PASS. Commit: "Sign in to YouTube".

### Task 3: The upload

**Files:** Create `youtube/upload.py`, `tests/test_youtube_upload.py`. Extend `tests/fakes/youtube.py` with the resumable protocol.

**Interfaces, produced:**

```python
PIECE = 8 * 1024 * 1024
@dataclass(frozen=True)
class Details:
    title: str; description: str; visibility: str; publish_at: datetime | None; made_for_kids: bool
def metadata(d: Details) -> dict[str, Any]
@dataclass(frozen=True)
class Uploaded: video_id: str; privacy: str; publish_at: datetime | None
class Cancelled(Exception): ...
class Unfinished(Exception): ...                # YouTube may have the whole video
def upload(http: httpx2.Client, file: BinaryIO, size: int, d: Details, access: Access, *,
           progress: Callable[[int], None], cancelled: Callable[[], bool],
           sleep: Callable[[float], None] = time.sleep,
           clock: Callable[[], float] = time.monotonic) -> Uploaded
```

Protocol, which the signature does not determine:

1. `POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status` with the metadata, `X-Upload-Content-Length` and `X-Upload-Content-Type: video/*`. Safe to repeat: no video exists yet. The `Location` answer must be https on a `googleapis.com` host, else `YouTubeError`.
2. `PUT` each piece with `Content-Range: bytes a-b/size`. `308` means continue from the end of its `Range` header plus one, or from 0 without that header. `200`/`201` is the finished video.
3. On no connection or 5xx: wait 1, 2, 4 … up to 60 seconds, then `PUT` nothing with `Content-Range: bytes */size` to ask what arrived. That answer is read as in step 2.
4. On 401: `access.token(fresh=True)` once per piece, then ask as in step 3.
5. No progress for 600 seconds, or 404/410 for the upload address: `Unfinished` if every byte has been sent at least once, else `YouTubeError`. Never go back to step 1 after a piece has been sent.
6. `cancelled()` is checked before each piece and during waits, but not once the last piece has gone.

- [ ] Write failing tests (use `PIECE` patched to 256 KiB and a fake clock):
  - `metadata` for each visibility. Scheduled gives exactly `{"privacyStatus": "private", "publishAt": "2027-01-05T18:00:00Z", "selfDeclaredMadeForKids": False}`; `publishAt` is absent otherwise.
  - The bytes received equal the file for sizes 1, exactly one piece, and 2.5 pieces.
  - The server keeps only part of a piece: the next starts where it says. The connection drops mid-way: resumes, one session only.
  - The answer to the last piece is lost and the query answers `200`: `Uploaded`, one session only. The query never answers: `Unfinished`.
  - 401 midway: one new token, then finished. 403 `quotaExceeded`: the message from Task 2, no retry.
  - Cancel between pieces and while waiting: `Cancelled`. Cancel after the last piece: `Uploaded`.
  - The upload address is not in any raised error or in `caplog.text` at DEBUG for `churchclips` loggers.
- [ ] Run `uv run pytest tests/test_youtube_upload.py -q`; expect FAIL. Implement; expect PASS. Commit: "Upload a video to YouTube, carrying on after a dropped connection".

### Task 4: What may be sent, and the queue

**Files:** Create `youtube/service.py`, `youtube/sender.py`, `tests/test_youtube_service.py`, `tests/test_youtube_sender.py`. Modify `vertical/service.py`, `web/routes/vertical.py`, `web/routes/pages.py`, `review/own_clips.py`, `web/app.py`.

**Interfaces, produced:**

```python
# vertical/service.py (moved; the route calls it)
def made_file(session: Session, c: CandidateRow, settings: Settings) -> tuple[Path | None, bool]

# youtube/service.py
class SendError(ValueError): ...                # message for the person
@dataclass(frozen=True)
class Item: kind: str; sermon_id: int; candidate_id: int | None; path: Path; size: int; mtime_ns: int; fingerprint: str | None
def clip_item(session: Session, candidate_id: int, settings: Settings) -> Item    # raises SendError
def read_details(form: Mapping[str, str], now: datetime, zone: tzinfo | None = None) -> Details   # raises SendError
def confirm_mark(item: Item, d: Details, channel_id: str) -> str                  # sha256 of all of it
def earlier(session: Session, item: Item) -> list[UploadRow]                      # sent or unfinished, newest first
def active(session: Session, *, sermon_id: int | None = None, candidate_id: int | None = None) -> UploadRow | None  # waiting or sending
def add(session: Session, item: Item, d: Details, settings: Settings, mark: str, again: bool) -> UploadRow
def recheck(session: Session, row: UploadRow, settings: Settings, now: datetime) -> Path   # raises SendError
def mark_unfinished(session: Session) -> None

# youtube/sender.py
class Sender:
    def __init__(self, sessions, settings: Callable[[], Settings], vault: Vault,
                 http: Callable[[], httpx2.Client]) -> None: ...
    def put(self, upload_id: int) -> None: ...
    def sent_share(self, upload_id: int) -> float: ...
    def cancel(self, upload_id: int) -> bool: ...   # False once YouTube has the whole file
    def busy(self) -> bool: ...
```

`create_app` sets `app.state.vault`, `app.state.http_youtube` and `app.state.sender`, and calls `mark_unfinished`.

Messages: not approved "Approve the clip first." · no file "Make the clip first." · changed "This clip changed since it was made. Make it again first." · mark differs "Something changed since you reviewed this. Check it again." · active "This is already being sent." · earlier without `again` "You sent this before." · time under 15 minutes "Choose a time at least 15 minutes from now." · skipped hour "That time doesn't exist that day, because the clocks change." · made for kids unanswered "Say whether it is made for kids. YouTube requires an answer." · release passed while waiting "Its release time passed while it waited. Choose a new one."

- [ ] Write failing tests:
  - Each message above, from the service directly. `add` with two threads and the same mark makes one row.
  - `confirm_mark` differs when any one of title, description, visibility, time, kids, channel, size, mtime or fingerprint differs.
  - `read_details` with `America/Chicago`: `2027-01-05 12:00` becomes 18:00 UTC; `2027-03-14 02:30` is refused.
  - `recheck` refuses a clip nudged, unapproved, or whose file size or mtime changed; and a different connected channel.
  - Three rows sent in order, never two at once. A failed one doesn't stop the next. A waiting one can be cancelled and never reaches YouTube.
  - YouTube answers with another visibility than asked: status `sent`, message "Sent, but YouTube made it private. Check it in YouTube Studio."
  - `Unfinished`, and a row left `sending` or `waiting` at start-up. Sending becomes `unfinished` with "Didn't finish. Check YouTube Studio before sending it again."; waiting becomes `cancelled` with "The app closed before this was sent."
  - Making a clip again, removing it, or removing its sermon is refused while active: "Wait for the YouTube upload to finish, or cancel it."
- [ ] Run both test files; expect FAIL. Implement: `add` holds a module lock around the check and the insert; the worker calls `recheck` immediately before opening the file and commits `sending` before the first request. Run them plus `tests/test_vertical.py tests/test_own_clips.py tests/test_web.py`; expect PASS. Commit: "Only send what a person confirmed, one video at a time".

### Task 5: Pages for connecting and sending

**Files:** Create `web/routes/youtube.py`, `web/templates/youtube.html`, `partials/youtube_form.html`, `partials/youtube_review.html`, `partials/youtube_status.html`, `tests/test_youtube_pages.py`. Modify `web/app.py`, `partials/settings_tabs.html`, `partials/vertical_notes.html`, `web/routes/vertical.py`, `web/static/app.css`.

| Route | Does |
|---|---|
| `GET /settings/youtube` | guide, or the connected channel |
| `POST /settings/youtube/connect` | takes client id and secret, opens the computer's browser with `webbrowser.open`, waits in a job of kind `youtube` |
| `POST /settings/youtube/disconnect` | removes both secrets and the channel; client id stays |
| `POST /settings/youtube/description` | saves the usual description |
| `GET /youtube/clips/{id}/form` | the form |
| `POST /youtube/clips/{id}/review` | checks, then the confirm step with its mark; sends nothing |
| `POST /youtube/clips/{id}/send` | `add`, then `Sender.put` |
| `GET /youtube/uploads/{id}` | status, polled each second while active |
| `POST /youtube/uploads/{id}/cancel` | cancel |

Fixed copy: settings page starts "You're in control. Nothing is sent to YouTube until you confirm it, one video at a time." From another computer: "Do this on the computer that runs ChurchClips Finder." (403). By Disconnect: "This removes the sign-in from this app only. To end access at Google, use its permissions page. That can also sign out Stream Scheduler if it uses the same Google project."

- [ ] Write failing tests:
  - Connecting saves secrets in the vault only: neither the config file, the database file, nor any page contains them. A Google error leaves the earlier connection as it was. Client id not ending in `.apps.googleusercontent.com` is refused.
  - Disconnect makes no request to Google, and is refused while an upload is active.
  - The guide has the seven steps, the Stream Scheduler shortcut, the 7-day Testing note and the 15-minute note.
  - The button shows only for an approved clip with a file that is up to date; changed since says to make it again; not connected links to Settings.
  - Review sends nothing and says channel, title and "It goes public on Tuesday, January 5 at 12:00 PM Central" style time with the computer's zone name.
  - Send without a mark, or with an old one, sends nothing and shows the review again. A title `Grace & "Peace" 🎉` is escaped on the page and reaches the fake unchanged.
  - Kids has no choice picked the first time, and the last answer after that. Visibility starts at Private.
  - Every POST here is 403 from a client address that isn't loopback, including with `web.host = "0.0.0.0"`.
  - Sent shows **Open on YouTube** (`https://www.youtube.com/watch?v=ID`) and **Open in YouTube Studio** (`https://studio.youtube.com/video/ID/edit`).
- [ ] Run; expect FAIL. Implement. The form goes in `vertical_notes.html`'s place beside the made file, so framing changes redraw whether it can be sent; a form being typed in is kept (its own element, loaded by its button). Run; expect PASS.
- [ ] Look at the settings page, form, review and status in Chromium at 1280 and 375 wide, light and dark, against the fake. Commit: "Connect YouTube and send a clip from its card".

### Task 6: The packaged app

**Files:** Modify `packaging/ChurchClips-Finder.spec`, `desktop.py`, `THIRD_PARTY_LICENSES.md`, `tests/test_mac_app.py`.

- [ ] Write failing tests: `selftest` visits `/settings/youtube` and says `keychain = ` plus `Vault().where()`, failing when `Vault().available()` is non-empty in a frozen app; the window's closing handler asks only while `sender.busy()`, and returns `False` when the person says to stay.
- [ ] Run `uv run pytest tests/test_mac_app.py -q`; expect FAIL. Implement: add `copy_metadata("keyring")` and `collect_submodules("keyring.backends")` to the spec. Closing text: "A video is still being sent to YouTube. Close anyway?". Run; expect PASS. Commit: "Include the keychain in the app, and ask before closing during an upload".

### Task 7: Rules and wording

**Files:** Modify `CLAUDE.md`, `ROADMAP.md`, `README.md`, `src/churchclips/CHANGELOG.md`, `docs/index.html`, `web/app.py` (docstring), `web/templates/models.html`, `partials/export_panel.html`; test in `tests/test_youtube_pages.py`.

- [ ] Write a failing test, `test_no_page_says_video_never_leaves`: neither `docs/index.html` nor any template contains "never leaves your computer", "never leaves this computer" or "Exports stay on this computer", and each new sentence in the spec's wording table is present.
- [ ] Copy the wording from the spec's "Rules that change" and "Wording: you're in control" word for word. ROADMAP: move YouTube to a built "Phase 3, part 1"; keep the pastor question open. Changelog, under Next version: "**Send to YouTube:** connect your channel, then send a finished clip now or schedule its release. You're in control: nothing is sent until you confirm it."
- [ ] Run the test and then the whole suite, ruff check and format; expect PASS. Commit: "Say that you're in control of your videos and data". Push.

**Stop here** for review and the hand checks below before pull request 2.

---

# Pull request 2: the full sermon

### Task 8: Send the full sermon, with a thumbnail

**Files:** Modify `youtube/service.py`, `youtube/upload.py`, `youtube/sender.py`, `web/routes/youtube.py`, `web/templates/review.html`, `partials/youtube_form.html`, `partials/youtube_review.html`, `CHANGELOG.md`, `README.md`. Tests in `tests/test_youtube_sermon.py`.

**Interfaces, produced:**

```python
def sermon_item(session: Session, sermon_id: int, settings: Settings) -> Item     # kind "sermon", no fingerprint
def keep_thumbnail(data: bytes, settings: Settings) -> str     # sha256 name in <data_dir>/youtube-thumbnails; raises SendError
def set_thumbnail(http: httpx2.Client, access: Access, video_id: str, path: Path) -> None
```

`confirm_mark` gains `thumbnail: str = ""`. `UploadRow` gains `thumbnail: str | None` in migration `0013`. Routes: `/youtube/sermons/{id}/form`, `/review`, `/send`.

- [ ] Write failing tests:
  - The original file is sent, never `proxy_path`. A missing file says "The sermon video isn't where it was: PATH". A size other than `Sermon.file_size` says "The file at that place isn't the video you added."
  - It works with no approved clip and no finished run. The card shows length and size.
  - A thumbnail is checked by its content (Pillow format JPEG or PNG), not its name; over 2 MB is refused. A refused thumbnail leaves status `sent` with "Sent, but YouTube didn't take the thumbnail: …".
  - Changing the thumbnail after review needs a new review. Its kept copy is deleted once no waiting or sending row uses it.
  - A 100 MB sparse file goes up with never more than one `PIECE` read at a time (count the sizes passed to `read`).
- [ ] Run; expect FAIL. Implement; expect PASS. Look at the card at 1280 and 375 wide. Whole suite and ruff. Commit: "Send the full sermon to YouTube". Push.

---

## Checked by hand before release (a person, on a Mac and on Windows)

- [ ] Connect with a new client in the Stream Scheduler Google project; Stream Scheduler still works after connecting and after disconnecting here.
- [ ] Send a private clip. Confirm YouTube kept it private, then delete it.
- [ ] Schedule a clip 20 minutes ahead, close the app, and see it go public.
- [ ] Send a sermon over 15 minutes; turn the internet off for a minute part-way; it carries on.
- [ ] Close the window during an upload: it asks, and staying keeps the upload going.
- [ ] Search the app's log for `upload_id`, `ya29.` and `GOCSPX`: nothing found.
