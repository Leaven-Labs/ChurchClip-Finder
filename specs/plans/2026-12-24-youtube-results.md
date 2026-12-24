# YouTube Results and Suggested Release Times Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One page shows how the videos sent from this app did on YouTube, and the schedule form suggests a release time and a day of the week when the channel's own past supports it.

**Architecture:** `youtube/results.py` reads numbers from YouTube and keeps them in memory; `youtube/timing.py` is pure arithmetic with no network. The page draws at once from the `uploads` table, then loads the numbers with HTMX. Nothing is written to disk.

**Tech Stack:** Python 3.12, httpx2, numpy, FastAPI, Jinja2, HTMX, pytest. No new library except `tzdata`, on Windows only.

**Spec:** `specs/2026-12-24-youtube-results-design.md`

## Global Constraints

- CLAUDE.md applies. This work only reads from YouTube. Permissions stay exactly `youtube.upload` and `youtube.readonly`.
- YouTube is asked only when someone opens the results page or the schedule form, or presses Refresh. Never in the background.
- Numbers stay in memory for at most 6 hours, and are dropped when the channel changes. Never in the database, config or logs.
- An unknown number is `None` and shows as "–", never 0.
- Clips and full sermons are never compared with each other.
- First 7 days: the release date and the six days after, in YouTube's days (US Pacific). Ready 10 days after the release date.
- Compared videos: public, released in the last 12 months, newest 200, no livestreams or premieres. By length when not sent from the app: at most 180 seconds is a clip, at least 900 seconds a sermon, anything between is left out.
- A suggestion needs all four rules in the spec: 5 videos in each of two groups; 25% ahead; still ahead without its most-watched video; at most 1 in 40 shuffles, shuffled only within the other grouping, 1,999 shuffles with a fixed seed.
- The app never changes a date or time without a click.
- No network in tests. Pages work at 375px wide, light and dark, plain English, no JS build step.
- Before each commit: `uv run ruff check . && uv run ruff format --check .` and that task's tests. Before each push: the whole `uv run pytest`.

## Review Focus

1. YouTube Analytics is not turned on in the Google project: views, likes and comments still show, with how to turn it on (Task 2).
2. The internet is off, or the sign-in has ended: the list of sent videos still shows, with a plain message (Task 2).
3. A release at 12:30 AM in this computer's zone is the day before in YouTube's days: the 7-day window starts on YouTube's date, the slot and weekday use the computer's (Tasks 1 and 4).
4. Mornings that nearly all fall on one weekday: the day is not credited for them (Task 4).
5. The schedule form while YouTube is slow or failing: it opens, reviews and sends as before (Task 5).

## Files

| File | Job |
|---|---|
| `youtube/results.py` | read numbers, keep them in memory |
| `youtube/timing.py` | slots, days, averages, the four rules |
| `web/routes/youtube_results.py` | the page, its numbers, the suggestion under the form |
| `web/templates/youtube_results.html`, `partials/results_{numbers,timing,suggestion}.html` | pages |

Paths are under `src/churchclips/` unless they start with `tests/` or `packaging/`.

---

# Part 1: results (first pull request)

### Task 1: Read the numbers

**Files:** Create `youtube/results.py`, `tests/test_youtube_results.py`. Modify `youtube/api.py`, `tests/fakes/youtube.py`, `pyproject.toml` (move `tzdata ; sys_platform == 'win32'` to the app's dependencies), `packaging/*.spec` (collect `tzdata` on Windows).

**Interfaces, produces:**
```python
@dataclass(frozen=True)
class Numbers:
    video_id: str
    views: int | None
    likes: int | None
    comments: int | None
    privacy: str
    published_at: datetime | None
    seconds: float | None
    live: bool

def numbers(http: httpx2.Client, access: Access, ids: Sequence[str]) -> dict[str, Numbers]
def week_of(released: datetime) -> tuple[date, date]      # first and last day, US Pacific
def ready_on(released: datetime) -> date                  # first day + 10
def first_weeks(http: httpx2.Client, access: Access, channel_id: str,
                released: Mapping[str, datetime], today: date) -> dict[str, int]
class AnalyticsOff(YouTubeError): ...

class Results:                                            # app.state.results
    def __init__(self, settings: Callable[[], Settings], vault: Vault,
                 http: Callable[[], httpx2.Client], clock: Callable[[], float] = time.monotonic) -> None
    def sent(self, rows: Sequence[UploadRow], *, fresh: bool = False) -> Sent
@dataclass(frozen=True)
class Sent:
    numbers: dict[str, Numbers]
    weeks: dict[str, int]
    trouble: str | None        # why some or all are missing, for the page
    analytics_off: bool
```

- [ ] **Step 1: Failing tests.** `numbers` with 120 ids makes 3 requests of at most 50, with `part=snippet,statistics,status,contentDetails,liveStreamingDetails`; a missing `likeCount` is `None`; `PT1M5S` is 65 seconds; an id YouTube leaves out is absent from the answer.
- [ ] `week_of(2026-12-22T13:00Z)` is `(Dec 22, Dec 28)` and `ready_on` is `2027-01-01`. `week_of(2026-12-22T06:30Z)`, 12:30 AM in Chicago, starts on Dec 21.
- [ ] `first_weeks` asks `https://youtubeanalytics.googleapis.com/v2/reports` once per first day, with `ids=channel==UC1`, `metrics=views`, `dimensions=video`, `filters=video==A,B`; asks for nothing that isn't ready; a video with no row is left out.
- [ ] A 403 with reason `accessNotConfigured` or `SERVICE_DISABLED` raises `AnalyticsOff`. For reads, a daily limit says "YouTube won't give any more numbers today. Try again tomorrow." and not the upload message.
- [ ] `Results.sent`: a second call within 6 hours asks nothing; after 6 hours, with `fresh=True`, or on another channel it asks again; `fresh` within 60 seconds of the last asking doesn't; rows of another channel are never asked for; `AnalyticsOff` still returns `numbers`; no connection returns empty dicts and `trouble`; a 401 is tried once more with a fresh token; nothing it logs contains a token.
- [ ] **Step 2:** `uv run pytest tests/test_youtube_results.py -q`. Expected: fails on import.
- [ ] **Step 3: Implement.** One lock around asking, so two open pages ask once. The fake gains `stats: dict[str, dict]`, `weeks: dict[str, int]` and `analytics_on: bool`.
- [ ] **Step 4:** The same command passes. Commit "Read views, likes and first-week views from YouTube".

### Task 2: The results page

**Files:** Create `web/routes/youtube_results.py`, `web/templates/youtube_results.html`, `partials/results_numbers.html`, `tests/test_youtube_results_page.py`. Modify `web/app.py` (state, router), `web/templates/base.html` (menu entry, only with a channel connected), `web/static/app.css`.

**Interfaces:** Consumes Task 1. Routes `GET /youtube/results` (from the database alone) and `GET /youtube/results/numbers?fresh=1` (asks YouTube). Release time of a row: `publish_at`, or `finished_at` for one sent as public.

- [ ] **Step 1: Failing tests.** The page answers with no request to YouTube; its box has `hx-get="/youtube/results/numbers" hx-trigger="load"`. Rows show newest first, as in `specs/images/youtube-results-page.png`, without the timing cards. Only `sent` rows show.
- [ ] A scheduled video says "Scheduled" and when; one in its first week says "ready Jan 1"; hidden likes are "–"; a removed one says "Not on YouTube any more"; one sent to another channel says so and has no numbers; private and unlisted ones say which.
- [ ] Analytics off: views and likes show, with "Turn on YouTube Analytics to see first-week views" and a link to `/settings/youtube`. No connection: the list shows with the message. No sent videos: "Nothing sent yet." No channel: a link to connect one, and no menu entry.
- [ ] A title with `&`, quotes and emoji is shown safely.
- [ ] **Step 2:** `uv run pytest tests/test_youtube_results_page.py -q`. Expected: 404s.
- [ ] **Step 3: Implement**, with the layout and styles of the mockup, including the stacked rows at 375 wide.
- [ ] **Step 4:** The tests pass. Look at the page at 1280 and 375 wide, light and dark. Commit "Show how sent videos did on YouTube".

### Task 3: Setup guide and words

**Files:** Modify `web/templates/youtube.html`, `README.md`, `ROADMAP.md`, `CHANGELOG.md` (in `src/churchclips/`), `docs/index.html` only if it lists features. Test in `tests/test_youtube_pages.py`.

- [ ] **Step 1: Failing test.** Step 2 of the guide also links `https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com`; with a channel connected, a card "See first-week views" explains turning it on, without connecting again. The last step names what "seeing your channel" now covers: its name, videos and numbers.
- [ ] **Step 2: Implement;** run the whole suite and ruff. Commit "Explain YouTube Analytics in the setup guide".
- [ ] **Step 3: By hand, with a real channel, listed in the pull request:** numbers match YouTube Studio; the message with Analytics off; no new sign-in is needed; for a video that was scheduled, whether YouTube's published time is its release or its upload. The last one decides Task 4's `published_at` rule.

---

# Part 2: release times and days (second pull request)

**Gate. Don't start until both are answered:**
1. Someone has read YouTube's developer policies (III.E.4) and derived metrics policy. If suggestions aren't allowed, leave out `suggest`, Task 5 and the highlighted box; keep the bars.
2. Task 3's published time check. If it is the upload time, videos from outside the app that were scheduled can't be placed, so leave out every video from outside the app whose two times can't be told apart.

### Task 4: Compare and suggest

**Files:** Create `youtube/timing.py`, `tests/test_youtube_timing.py`. Modify `youtube/results.py`.

**Interfaces, produces:**
```python
@dataclass(frozen=True)
class Past:
    released: datetime          # with a zone
    views: int                  # in the first 7 days
@dataclass(frozen=True)
class Group:
    key: int                    # slot 0-7 or weekday 0-6 with Sunday 0
    label: str                  # "6–9 AM", "9 AM–noon", "Tuesday"
    videos: int
    average: int | None         # None under 5 videos
@dataclass(frozen=True)
class Best:
    group: Group
    next: Group
@dataclass(frozen=True)
class Timing:
    times: list[Group]          # only slots with a video, in order
    days: list[Group]
    best_time: Best | None
    best_day: Best | None
    clock: time | None          # the time to offer
    enough: bool                # two slots or two days with 5 videos

def timing(past: Sequence[Past], zone: tzinfo | None = None) -> Timing
def next_day(weekday: int, start: date) -> date
# Results:
def past(self, rows: Sequence[UploadRow]) -> dict[str, list[Past]]   # "clip" and "sermon"
```

- [ ] **Step 1: Failing tests, comparing.** 5:59 AM and 6:00 AM fall in different slots; the slot follows local time on both sides of a clock change; a group of 4 has no average; Sunday comes first; the clock is the commonest release time in the slot to the nearest half hour, the earlier one on a tie.
- [ ] **Failing tests, each rule alone:** 4 and 20 videos give nothing; 24% ahead gives nothing; ahead only because of one video gives nothing; a clear lead gives `Best` with the next best named; the same numbers in another order give the same answer.
- [ ] **Failing test, disguise:** 60 videos, mornings twice as well, 9 in 10 mornings on Tuesday: never `best_day`.
- [ ] **Failing test, luck:** 300 simulated channels with a fixed seed (log-normal views, sigma 0.7, 100 videos on 7 days and 3 slots) with no effect: at most 8% get any suggestion. With one time twice as good: at least 85% get it. Runs in under 10 seconds.
- [ ] **Failing tests, `past`:** reads the uploads list from `channels?part=contentDetails`, then `playlistItems`, then `numbers`; stops at 12 months or 200 videos; leaves out private, unlisted, live, 200-second and not yet ready videos; a video sent from the app keeps its own kind and release time.
- [ ] **Step 2:** `uv run pytest tests/test_youtube_timing.py -q`. Expected: fails on import.
- [ ] **Step 3: Implement.** The luck check, for one grouping with the other as `strata`:

```python
keep = np.isin(groups, eligible)
y, g, s = np.log1p(views[keep]), groups[keep], strata[keep]
shuffled = np.tile(y, (1999, 1))
for v in np.unique(s):
    at = np.flatnonzero(s == v)
    shuffled[:, at] = rng.permuted(shuffled[:, at], axis=1)
def lead(rows):                       # best group's mean minus the next best's
    means = np.sort(np.stack([rows[..., g == k].mean(-1) for k in eligible], -1), -1)
    return means[..., -1] - means[..., -2]
luck = (1 + (lead(shuffled) >= lead(y) - 1e-9).sum()) / 2000      # must be at most 1/40
```
  The best group by plain average must also be the best by `y`. Sort the videos by time and views first, so their order never matters.
- [ ] **Step 4:** The tests pass. Commit "Compare release times and days, and tell a pattern from luck".

### Task 5: Bars and suggestions on the pages

**Files:** Create `partials/results_timing.html`, `partials/results_suggestion.html`, `web/static/suggest.js`. Modify `web/routes/youtube_results.py`, `youtube_results.html`, `partials/youtube_form.html`, `base.html`, `app.css`, `README.md`, `ROADMAP.md`, `CHANGELOG.md`. Tests in `tests/test_youtube_results_page.py`.

**Interfaces:** Routes `GET /youtube/results/timing` and `GET /youtube/suggestion/{clip|sermon}?box=ID&date=YYYY-MM-DD`.

- [ ] **Step 1: Failing tests, page.** Clips and sermons in separate cards, each with "Time of day" and "Day of the week"; "3 videos, needs 5" without a bar; the highlighted box names only what is clearly ahead; "Not enough videos yet to compare." otherwise.
- [ ] **Failing tests, form.** The form's own answer asks YouTube nothing and holds a box with `hx-trigger="load"`; the suggestion has the spec's wording with both counts; "Use 7:00 AM" and "Use Tuesday, Dec 29" are `type="button"` with `data-time` or `data-date`; the day is the first on or after the form's date that is at least 15 minutes ahead; any `YouTubeError` answers with an empty box, status 200; a form without a suggestion reviews and sends as before.
- [ ] **Step 2:** Run them; they fail. **Step 3: Implement.** `suggest.js` listens on `document` for clicks on `[data-time], [data-date]` and fills the inputs of the closest `form`. Bars are plain HTML in one colour with the numbers beside them.
- [ ] **Step 4:** In a browser at 1280 and 375 wide, light and dark: press both buttons, see the fields change and Review show them; go Back and see them kept. Whole suite and ruff. Commit "Suggest a release time and day when the channel's past shows one".
- [ ] **By hand, listed in the pull request:** with a real channel, the bars against YouTube Studio for three videos, and how long the first load takes.
