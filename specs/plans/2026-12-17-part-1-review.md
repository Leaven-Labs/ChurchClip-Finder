# Part 1: Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the finder again with any ready model, review every run's clips as one list, rescue rejected clips safely, and show how the clips came together.

**Architecture:** Stored runs never change. `review/board.py` combines them when a page or export asks. Validators report every problem with a code, and approval re-runs them on the server. Step times are saved by the pipeline and finder, and `review/story.py` turns them into sentences.

**Tech Stack:** Python 3.12, SQLAlchemy, Alembic, FastAPI, Jinja2, HTMX, pytest. No new dependencies.

**Spec:** `specs/2026-12-17-next-release-design.md`, Part 1 (and "Data", "Testing"). Parts 2 and 3 get their own plans.

## Global Constraints

- CLAUDE.md applies in full. A clip that raises an objection without its whole answer can never be approved, by any route.
- Prompts, ranking and what the finder rejects do not change. `rejection()` keeps returning the same text in the same order.
- Claude credentials are never read, only their presence.
- Migrations are additive. Existing rows keep working with the new columns empty.
- No network or model downloads in tests. Nothing from a real sermon in the repo.
- Page text is plain English. "Tokens" never appears in the story card.
- Plans and specs stay out of `docs/` (the public website).
- Each commit: `uv run ruff check . && uv run ruff format --check . && uv run pytest -q` passes. End commit messages with the session's Co-Authored-By line.

## Review Focus

1. Clip lengths changed in Settings after a run: clips that passed then can still be approved (Task 3).
2. A model in the picker becomes unavailable before the button is pressed: a clear message, and no run starts (Task 7).
3. A re-run fails partway: earlier clips and decisions are still listed (Task 4).
4. A sermon is transcribed again but not searched again: its clips stay visible (Task 4).
5. An old run's answer file is missing or damaged: the story leaves those lines out (Task 8).

## Files

| File | Job |
|---|---|
| `finder/validators.py` | every problem with a code; stretch a range over its answers |
| `core/models.py`, `core/migrations/versions/0008_review.py` | step times, approved-anyway record |
| `finder/llm_finder.py`, `finder/service.py`, `transcribe/pipeline.py` | measure and store step times |
| `review/service.py` | decisions, approve anyway, include the answer |
| `review/board.py` (new) | one list across runs |
| `review/story.py` (new) | "How it came together" |
| `export/cutlist.py`, `export/render.py` | export a list of clips, not a run |
| `web/cards.py` (new) | what one clip card needs, for every route that draws one |
| `web/model_choices.py` (new) | models ready to run now |
| `web/routes/*`, `web/templates/*` | pages |
| `tests/board_fixture.py` (new) | add extra runs to the synthetic sermon |

Paths below are under `src/churchclips/` unless they start with `tests/`.

---

### Task 1: Report every problem

**Files:** Modify `finder/validators.py`. Test: create `tests/test_validators.py`.

**Produces:**

```python
@dataclass(frozen=True)
class Problem:
    code: str      # "range", "too_short", "too_long", "excluded", "unanswered_setup"
    message: str

OVERRIDABLE = frozenset({"too_short", "too_long", "excluded"})

def problems(p: Proposal, count: int, sermon_map: SermonMap, length: float | None,
             min_seconds: float, max_seconds: float) -> list[Problem]
def with_answers(start: int, end: int, sermon_map: SermonMap) -> tuple[int, int]
```

`rejection()` keeps its signature and returns `problems(...)[0].message` or None.

- [ ] **Step 1: Write the failing tests.** Build maps with `SermonMap.model_validate`; a helper `clip(start, end)` returns a `Proposal`.

```python
SETUP = {
    "summary": "earn it",
    "raise_start": 20,
    "raise_end": 21,
    "answer_start": 22,
    "answer_end": 24,
}


def test_too_long_does_not_hide_a_missing_answer():
    found = problems(clip(12, 21), 60, sermon_map(setups=[SETUP]), 52.0, 20, 45)
    assert [p.code for p in found] == ["too_long", "unanswered_setup"]


def test_rejection_is_still_the_first_problem():
    assert rejection(clip(12, 21), 60, sermon_map(setups=[SETUP]), 52.0, 20, 45).startswith(
        "too long"
    )


def test_bad_range_is_the_only_problem():
    assert [p.code for p in problems(clip(70, 75), 60, sermon_map(), None, 20, 45)] == ["range"]


def test_answers_are_included_wherever_they_are():
    assert with_answers(18, 21, sermon_map(setups=[SETUP])) == (18, 24)  # later
    early = {**SETUP, "answer_start": 10, "answer_end": 12}
    assert with_answers(18, 21, sermon_map(setups=[early])) == (10, 21)  # earlier
    second = {**SETUP, "raise_start": 24, "raise_end": 25, "answer_start": 26, "answer_end": 29}
    assert with_answers(18, 21, sermon_map(setups=[second, SETUP])) == (18, 29)  # leads to another
    assert with_answers(30, 35, sermon_map(setups=[SETUP])) == (30, 35)  # nothing to do
```

- [ ] **Step 2:** `uv run pytest tests/test_validators.py -q`. Expected: import error for `problems`.
- [ ] **Step 3: Implement.** Keep today's check order and message wording. A bad range returns at once. Report every excluded range and setup that applies. `with_answers` repeats over all setups until nothing changes.
- [ ] **Step 4:** Full test run passes, including the unchanged `tests/test_finder.py`.
- [ ] **Step 5:** Commit: `Report every problem with a clip, not only the first`.

### Task 2: Save how long each step takes

**Files:** Modify `core/models.py`, `finder/llm_finder.py`, `finder/service.py`, `transcribe/pipeline.py`. Create `core/migrations/versions/0008_review.py`. Test: `tests/test_finder.py`, `tests/test_find.py`, `tests/test_pipeline.py`, `tests/test_database.py`.

**Produces:**
- `Transcript.timings: dict | None` with seconds under `audio` (extraction), `download` (only if one happened) and `transcribe`.
- `Run.timings: dict | None` and `FinderRun.timings: dict[str, float]` with seconds under `map`, `candidates`, `checks`, `choose`.
- `CandidateRow.override: list[dict] | None`, entries `{"code", "message"}`, used in Task 3.

- [ ] **Step 1: Write the failing tests.**
  - `test_database.py`: the head version is `"0008"`.
  - `test_finder.py`: a recorded run has `set(run.timings) == {"map", "candidates", "checks", "choose"}`, all values `>= 0`.
  - `test_finder.py`: with a provider whose `parallel` is 4 and whose light calls each sleep 0.05 s, `timings["checks"]` is less than the sum of those calls' seconds.
  - `test_find.py`: the stored `Run.timings` equals the finder's; a failed run stores the steps it finished.
  - `test_pipeline.py`: a fake transcriber with `needs_download() -> True` and a `download()` that sleeps 0.05 s gives `timings["download"] >= 0.05`; `download()` is called before `transcribe()`, once. With `needs_download() -> False`, there is no `download` key. A transcriber without `needs_download` (mlx-whisper) gets no `transcribe` key, because its time may include a download.
- [ ] **Step 2:** Run those files. Expected: failures on `timings` and the version.
- [ ] **Step 3: Implement.** All three columns are nullable JSON, added with `batch_alter_table` like `0007_tracking.py`. Measure with `time.perf_counter()` around each stage, so retries and side-by-side checks count as time waited. `choose` covers code checks plus ranking. In the pipeline, when a download is needed and the transcriber has `download`, call it and time it before `transcribe()`; turn any error that isn't a `TranscriptionError` into one that says the speech model couldn't be downloaded. `transcribe_seconds` keeps its meaning.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Save how long each step takes`.

### Task 3: Approve anyway, and include the answer

**Files:** Modify `review/service.py`, `web/routes/actions.py`, `web/routes/vertical.py` (`card`), `web/routes/pages.py`, `web/templates/partials/candidate.html`. Create `web/cards.py`. Test: `tests/test_web.py`.

**Consumes:** Task 1's functions, Task 2's `override`.

**Produces:**

```python
# review/service.py
def problems_now(c: CandidateRow, sentences: list[Sentence], clips: ClipSettings) -> list[Problem]
def decide(session, candidate_id, action, reason="", note="", *, sentences, clips) -> CandidateRow
    # action also accepts "approve_anyway"
def include_answer(session, candidate_id, sentences, clips) -> CandidateRow

# web/cards.py
@dataclass
class Card:
    problems: list[Problem]
    blocked: bool           # has unanswered_setup or range
    vertical: dict | None
def cards_for(request, session, candidates) -> dict[int, Card]   # by candidate id
def card_response(request, session, c, error=None) -> HTMLResponse
```

`candidate.html` reads `cards[c.id]`. `actions._card` and `vertical.card` are replaced by `card_response`, which sends the `decided` trigger only when there is no error, for decisions and nudges as today.

- [ ] **Step 1: Write the failing tests**, posting to the real routes. The fixture has clip 41–48 (46 s, too long), 2–7 (excluded), 18–23 (missing answer) and 70–75 (bad range).

```python
def test_approve_anyway_records_what_was_accepted(...):
    # 41-48: "approve" is refused and stays proposed; "approve_anyway" approves
    assert row.status == "approved"
    assert [o["code"] for o in row.override] == ["too_long"]
    assert "Approved anyway" in card
    # undo clears it; approving again and then nudging also clears it and un-approves
    assert row.override is None and row.status == "proposed"

@pytest.mark.parametrize("action", ["approve", "approve_anyway"])
def test_a_missing_answer_is_always_refused(...):
    # 18-23, and again after setting failed_check to None and to "too long" directly in the database
    assert "Can't approve: plays setup" in html.unescape(card)
    assert row.status == "proposed"

def test_include_the_answer(...):
    # POST /candidates/{18-23}/include-answer
    assert (row.edited_start_index, row.edited_end_index) == (18, 24)
    assert row.failed_check is None

def test_including_the_answer_can_make_a_clip_too_long(...):
    # max_seconds lowered to 36 first: the result offers approve_anyway with too_long

def test_changed_lengths_dont_block_clips_that_passed(...):
    # max_seconds (and target_seconds) lowered to 25 after the run: clip 4-9 (33 s, failed_check None) still approves

def test_bad_range_cannot_be_approved(...):  # 70-75, both actions
```

- [ ] **Step 2:** Run them. Expected: failures on the unknown action and missing route.
- [ ] **Step 3: Implement the service.** `problems_now` recomputes from the current range and the clip's own run's sermon map. When `failed_check` is None it leaves out length problems, since Settings promises earlier clips keep their checks. `approve` refuses on any problem. `approve_anyway` refuses if any code is outside `OVERRIDABLE`, and otherwise stores them in `override`. Keep the wording "Can't approve: …". `undo`, `nudge`, `include_answer` and `reject` clear `override`. `include_answer` sets the edited range from `with_answers`, then rechecks.
- [ ] **Step 4: Implement the card.**
  - Show every problem, not only `failed_check`.
  - Overridable only: **Approve anyway**, with `hx-confirm` naming the problems.
  - `unanswered_setup`: **Include the answer**, and no approve button.
  - Approved with an override: `Approved anyway: <messages>`.
- [ ] **Step 5:** Full test run passes.
- [ ] **Step 6:** Commit: `Approve some failed clips anyway, and include a missing answer`.

### Task 4: One list across runs

**Files:** Create `review/board.py`, `tests/board_fixture.py`, `tests/test_board.py`.

**Produces:**

```python
@dataclass
class Moment:
    lead: CandidateRow
    others: list[CandidateRow]
    found_in: int          # runs that showed it (rank set)
    found_again: bool      # lead was rejected and a later run showed it

@dataclass
class Board:
    sermon: Sermon
    runs: list[Run]        # every run, newest first
    run: Run | None        # the chosen run, else the newest finished one
    only: bool             # limited to that run
    moments: list[Moment]
    worth_a_look: list[CandidateRow]
    needs_a_fix: list[CandidateRow]
    unusable: list[CandidateRow]

def build_board(session: Session, sermon_id: int, run_id: int | None = None) -> Board
def approved_clips(board: Board) -> list[CandidateRow]   # sermon order

# tests/board_fixture.py
def add_run(session, sermon, clips, *, model="second", transcript=None, status="succeeded") -> Run
    # clips: (start, end, rank or None, status); uses the fixture's sermon map
```

**Grouping**, which the signatures don't settle:

```
span(c)  = first sentence start .. last sentence end of the clip's ORIGINAL range,
           from its own run's transcript (so a nudge never moves a card);
           when that range was impossible, its current start and end times
pool     = ranked or decided clips of every finished run, whatever its transcript
same(a,b)= from different runs, and overlapping by more than half the shorter span
order    = approved, then rejected, then undecided; newest run first, then rank
for c in order:
    decided           -> new moment
    undecided         -> joins the first moment whose lead is the same; else new moment
found_in(lead)    = runs with a ranked clip that is the same as the lead, plus the lead's
                    own run if it is ranked; counted over the pool, not the moment's others
found_again(lead) = lead is rejected and a newer run has a ranked clip that is the same
```

Reuse `overlap_share` and `DUPLICATE_OVERLAP` from `finder/ranking.py`.

Sort moments: first those with a clip ranked in the newest run, by that rank; then the rest by best rank, then newest run, then start time.

The second-chance lists hold undecided, unranked clips of every finished run. A clip is left out if its exact span is already in a moment or was listed from the same or a newer run. No times: `unusable`. `failed_check` set: `needs_a_fix`. Otherwise `worth_a_look`. Each list is in sermon order.

With a `run_id` for a finished run of this sermon, the pool is that run alone and `only` is True. Any other `run_id` gives the combined board.

- [ ] **Step 1: Write the failing tests.**

```python
def test_same_moment_from_two_runs_is_one(...):           # 4-9 and 5-9: one moment, found_in == 2, newest leads
def test_a_decision_leads_over_a_newer_run(...):          # old approved 4-9 leads new 5-9
def test_two_approved_versions_both_show(...):            # both are leads, both in approved_clips
def test_rejected_then_found_again(...):                  # lead is the rejected clip, found_again is True
def test_overlaps_are_never_chained(...):                 # newest run 4-9, then 6-11, oldest 8-13: 6-11 folds, 8-13 stays separate
def test_clips_of_one_run_never_fold_together(...):
def test_a_nudge_does_not_move_a_card(...):               # found_in and grouping unchanged after edited range changes
def test_order_is_newest_run_then_earlier(...):
def test_decisions_survive_a_new_transcript(...):         # sentence numbers shifted by 3, same times: approved clip leads
def test_new_transcript_without_a_new_run(...):           # clips still listed
def test_failed_rerun_changes_nothing(...):               # board equals the one before the failed run
def test_single_run_view_and_unknown_run(...):
def test_second_chance_groups(...):                       # fixture run: 3 worth a look, 3 need a fix, 1 unusable
def test_no_finished_run(...):                            # run is None, every list empty
```

- [ ] **Step 2:** `uv run pytest tests/test_board.py -q`. Expected: import error.
- [ ] **Step 3: Implement.** Query sentence times by transcript id; don't load `Transcript` rows, whose word lists are large. A missing sermon raises `LookupError`, as `load_run` does.
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit: `Combine a sermon's runs into one list of clips`.

### Task 5: Export the whole sermon's clips

**Files:** Modify `export/cutlist.py`, `export/render.py`, `web/routes/export.py`, `web/routes/vertical.py`, `cli.py`, `web/templates/partials/export_panel.html`. Test: `tests/test_web.py`, `tests/test_vertical.py`.

**Consumes:** `build_board`, `approved_clips`.

**Produces:**

```python
def rows(clips: Sequence[CandidateRow]) -> list[dict]          # adds "run" and "model" to each clip
def to_json(sermon: Sermon, clips: Sequence[CandidateRow]) -> str
def to_csv(clips: Sequence[CandidateRow]) -> str
def export_dir(data_dir: Path, sermon: Sermon, run: Run | None = None) -> Path
    # exports/<slug>-<sermon id>, or exports/<slug>-run<id> with a run
def export_clips(sermon, clips, out_dir, ffmpeg=None, progress=None) -> list[Path]   # was export_run
```

Routes move from `/runs/{run_id}/…` to `/sermons/{sermon_id}/…`: `clips.json`, `clips.csv`, `export`, `vertical`, `export-panel`. They always cover the whole sermon, even when the page shows one run.

- [ ] **Step 1: Update existing tests to the new routes and folder, and add:**
  - Approvals from two runs appear together in `clips.json`, numbered in sermon order, each with its own `run` and `model`.
  - A vertical clip's file number matches its number in the cut list when approvals come from two runs.
  - `churchclips export` includes both runs; `--run <id>` includes one and writes to the `-run<id>` folder; `--run` with an unknown id exits 1 and says there's no such finished run.
- [ ] **Step 2:** Run them. Expected: 404s and signature errors.
- [ ] **Step 3: Implement.** Remove `approved(run)` from `review/service.py` once nothing calls it. `"run"` and `"model"` go last in `FIELDS` and leave the top of the JSON file.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Export every approved clip of a sermon, whichever run found it`.

### Task 6: The review page and sermon list

**Files:** Modify `web/routes/pages.py`, `review/service.py` (remove `RunView`, `load_run`, `runs_for`), `web/templates/review.html`, `web/templates/partials/candidate.html`, `web/templates/sermons.html`, `web/static/app.css`. Test: `tests/test_web.py`.

**Consumes:** `Board`, `cards_for`.

- [ ] **Step 1: Write or update the tests.**
  - Two identical runs: each shown clip appears once as a lead, with `Found twice`; three runs say `Found 3 times`.
  - A rejected clip found again shows `Found again`.
  - Other versions sit inside `Other cuts of this moment`.
  - `Second chance` has the headings `Worth a look`, `Needs a fix` and `Couldn't use`. The unusable clip has its reason and no buttons. An empty group has no heading.
  - The filter offers `All runs` plus each finished run; `?run=<id>` shows that run only.
  - The sermon list's Shown and Approved columns count the combined list.
  - A sermon with no finished run still shows Find clips.
- [ ] **Step 2:** Run them. Expected: text not found.
- [ ] **Step 3: Implement** with the app's existing card, pill, `details` and `caps` styles. Keep `id="cand-{{ c.id }}"` on every card, since HTMX swaps depend on it. Deciding swaps only that card; it moves to its new place on the next load.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Show one clip list with second chances on the review page`.

### Task 7: Run again with any model

**Files:** Create `web/model_choices.py`, `web/templates/partials/run_again.html`, `tests/test_run_again.py`. Modify `web/routes/add.py`, `web/templates/review.html`.

**Produces:**

```python
@dataclass(frozen=True)
class ModelChoice:
    id: str                  # "<provider>:<model>"
    provider: str
    model: str
    label: str
    where: str               # "on this computer", "on your network", or
                             # "sends the transcript's text to Anthropic"
def ready_choices(settings: Settings) -> list[ModelChoice]
def find_clips(..., start: float = 0.0, choice: ModelChoice | None = None) -> None
```

- `GET /sermons/{id}/run-again` returns the picker. The **Run again** button loads it.
- `POST /sermons/{id}/find` takes an optional `choice` form field. Empty means the model in Settings, as now.

- [ ] **Step 1: Write the failing tests**, with `installed_models`, `lmstudio_models`, `find_ant` and `claude_signed_in` patched.
  - All three providers ready: choices are built-in, then LM Studio, then Claude, with the labels above.
  - LM Studio raises `OSError`: the other choices are still listed.
  - Claude isn't listed without a sign-in or the key variable. It is listed when `ANTHROPIC_API_KEY` is set, and the value appears nowhere in the page.
  - The newest run's model is preselected and says `used last time`; otherwise the Settings model is; otherwise the first.
  - `about $0.04 last time` appears only when a run of this sermon with that model has `estimated_cost`.
  - Posting a choice calls `get_provider(settings, provider, model)`, and `app.state.settings` and the config file are unchanged.
  - Posting a choice that isn't ready starts no job and says `That model isn't ready any more. Choose another.`
  - No ready models: a link to `/settings/models` and no Run again button.
- [ ] **Step 2:** Run them. Expected: import error.
- [ ] **Step 3: Implement.** A server at `localhost`, `127.0.0.1` or `[::1]` is "on this computer". Use a 2 second timeout for LM Studio. Call `get_provider(settings)` unchanged when no choice is given, because existing tests patch it. The picker also says: `Your earlier clips and decisions stay.` and `Each run reads the sermon fresh, so expect some of the same clips and some new ones.` While a search runs, show its progress instead of the picker.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Run the finder again with any model that is ready`.

### Task 8: How it came together

**Files:** Create `review/story.py`, `web/templates/partials/story.html`, `tests/test_story.py`. Modify `web/routes/pages.py`, `web/templates/review.html`.

**Produces:**

```python
@dataclass(frozen=True)
class Line:
    text: str
    aside: str = ""
def spoken(seconds: float) -> str
def step_times(run: Run, answers_file: Path) -> tuple[dict[str, float], bool]   # times, checks are approximate
def story(session: Session, run: Run, data_dir: Path) -> list[Line]
```

**Exact copy:**

| Step | Text | Aside |
|---|---|---|
| audio | `Pulled the sound out of the video in {t}` | |
| transcribe | `Listened to {n} minutes in {t}` | `{x}× faster than sitting through it` |
| map | `Read the whole sermon in {t}` | `and found its big idea` |
| candidates | `Went looking for moments, {t}` | `{n} proposed` |
| checks | `Gave {n} clips a cold read, {t}` | `as if hearing them for the first time` |
| shown | `Kept the best {n}` | |

- [ ] **Step 1: Write the failing tests.**
  - `spoken`: 0.4 → `under a second`, 1 → `1 second`, 41.2 → `41 seconds`, 125 → `2 minutes 5 seconds`, 60 → `1 minute`.
  - Full data gives all six lines in order. A count of 1 says `1 clip`.
  - A 1,260 s sermon transcribed in 22 s says `57× faster than sitting through it`. Below 2× there is no aside.
  - No `Run.timings`: `map` and `candidates` are summed from the answer file by `purpose`, retries included; `checks` is the run's `seconds` minus those and reads `about 40 seconds`.
  - The answer file is missing, isn't JSON, or has entries without `seconds`: those lines are absent and nothing raises.
  - No `Transcript.timings`: `transcribe_seconds` is used, with no aside for the oldest transcript with that engine and model.
  - The page shows `How it came together`, and the card never contains `token`.
- [ ] **Step 2:** Run them. Expected: import error.
- [ ] **Step 3: Implement.** Use `raw_answers_path` from `finder/service.py`. The cold-read count is candidates with `scores`; "proposed" is all the run's candidates. Skip the audio line under 1 second, and the checks line when nothing was checked. The card follows the board's `run`. Show the run's cost in the run details when known.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Show how a sermon's clips came together`.

### Task 9: Docs, and a look at the real pages

**Files:** Modify `CLAUDE.md`, `ROADMAP.md` (4.5, 4.8), `README.md`, `CHANGELOG.md` (in `src/churchclips/`).

- [ ] **Step 1:** Add to CLAUDE.md rule 3: `A person may approve a clip that is too short, too long or in an excluded section; never one that raises a setup without its whole answer.`
- [ ] **Step 2:** Update ROADMAP and README for combined runs, second chances and `churchclips export --run`. Add an `## Unreleased` section to the changelog, including the new export folder and that `run` and `model` are now listed per clip.
- [ ] **Step 3:** Copy `~/Movies/ChurchClips` without its videos to the session's scratchpad. Point a config's `paths.data_dir` at the copy and serve it on a free port. Never run against the original.
- [ ] **Step 4:** Check in the browser, in light and dark, at full and phone width: the combined list, the single-run view, approve anyway, include the answer, the model picker, the story for an old run, and a cut list download. Run the finder again once with an installed built-in model, and check the new run's story against the clock.
- [ ] **Step 5:** Run the three checks in CLAUDE.md. Commit: `Describe combined runs and second chances`.
- [ ] **Step 6:** Delete the copy.
