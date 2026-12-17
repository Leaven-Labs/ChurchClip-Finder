# Part 2: Make Your Own Clip Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person picks sentences from the sermon's transcript and gets a clip that goes through the same checks, review and export as any other.

**Architecture:** A clip a person makes is a `candidates` row on the newest finished run, marked `made_by = "person"`, so nudging, approving, captions and exports work unchanged. The board, story and cut list treat it as the person's, not the model's. A cold read asked for by a person is stored apart from the finder's own record.

**Tech Stack:** Python 3.12, SQLAlchemy, Alembic, FastAPI, Jinja2, HTMX, plain JavaScript, pytest. No new dependencies.

**Spec:** `specs/2026-12-17-next-release-design.md`, Part 2 (and "Rules that still hold"). Builds on part 1, merged in pull request 24.

## Global Constraints

- CLAUDE.md applies in full. A clip that raises an objection without its whole answer can never be approved, by any route.
- A clip is one unbroken range of sentences. Its words and times come from the stored transcript, never from the page.
- Making a clip never approves it. A cold read is advice and never changes a clip's status.
- The cold read sees only the clip's own words.
- Prompts, ranking and what the finder proposes or rejects do not change.
- Clip text goes to Claude only when Claude is the model in Settings, and the page says so beside the button.
- Every change to a clip goes through `editing()` or its lock in `review/service.py`.
- Migrations are additive. No network or model downloads in tests. Nothing from a real sermon in the repo.
- Page text is plain English, works at 375px wide, and in light and dark.
- Nothing on the page reloads or replaces what a person may be typing, except the part they acted on.
- Each commit: `uv run ruff check . && uv run ruff format --check . && uv run pytest -q` passes.

## Review Focus

1. The transcript was open while a new run on a new transcript finished: the clip is still made from the sentences the person saw (Tasks 1 and 2).
2. "Make this clip" is pressed twice: one clip, not two (Task 1).
3. The last sentence is clicked before the first: the range is put in order (Tasks 1 and 2).
4. A clip is nudged while its cold read is running: the old result isn't shown for the new words (Task 3).
5. A clip is removed while vertical clips are being made: the job skips it and finishes (Task 1).

## Files

| File | Job |
|---|---|
| `core/models.py`, `core/migrations/versions/0010_own_clips.py` | who made a clip; a person's cold read |
| `review/own_clips.py` (new) | check a selection, make a clip, remove one |
| `review/board.py`, `review/story.py`, `export/cutlist.py` | treat a person's clips as theirs |
| `finder/clip_check.py` (new) | the cold read and consistency calls, shared by the finder and the button |
| `review/reread.py` (new) | run and store a cold read a person asked for |
| `web/routes/own_clips.py` (new), `web/routes/reread.py` (new) | routes |
| `web/templates/partials/{clip_maker,clip_check,reread}.html` (new) | page parts |
| `web/static/clipmaker.js` (new) | selecting sentences and finding text |

Paths are under `src/churchclips/` unless they start with `tests/`.

---

### Task 1: A clip a person makes

**Files:** Create `review/own_clips.py`, migration `0010_own_clips.py`, `tests/test_own_clips.py`. Modify `core/models.py`, `review/board.py`, `review/story.py`, `export/cutlist.py`, `web/routes/vertical.py`, `tests/test_database.py`, `tests/board_fixture.py`.

**Produces:**

- `CandidateRow.made_by: str`, `"finder"` (server default) or `"person"`
- `CandidateRow.reread: dict | None`, used in Task 3
- in `review/own_clips.py`:

| Name | Returns |
|---|---|
| `Selection` (frozen dataclass) | `start: int`, `end: int`, `start_time: float`, `end_time: float`, `problems: list[Problem]` |
| `finished_run(session, sermon_id, run_id=None)` | the newest finished `Run`, or that one; `ReviewError` if it isn't a finished run of this sermon |
| `check_selection(run, start, end, sentences, clips)` | `Selection`; changes nothing |
| `make_clip(session, run, start, end, title, sentences, clips)` | `tuple[CandidateRow, bool]`: the clip, and whether it is new |
| `remove_clip(session, candidate_id)` | `None`; `ReviewError` unless `made_by == "person"` |

**Rules:**

- A new clip has `made_by="person"`, `kind="other"`, `why="Chosen by you"`, no rank, status `proposed`. Its title is the person's, with spaces tidied, or the clip's first words, up to 60 characters and cut at a word. `idea` is the title.
- Cut points, text, flags and `failed_check` come from the existing `recheck`. `start > end` is put in order; a range outside the transcript is a `ReviewError`.
- The same run and range, made by a person and not edited, returns the existing clip.
- Making and removing happen inside the same lock as every other clip change.
- **Board:** in the combined view, a person's clip always leads its own moment, nothing folds under it, and it has no "Found" count. Undecided ones come first, in sermon order. Decided ones come after the finder's moments. It is never in a second-chance list. A single-run view, and `churchclips export --run`, leave them out.
- **Story:** proposed, cold-read and kept counts ignore them.
- **Cut list:** a last field, `made_by`. For a person's clip `model` is empty.
- The vertical job skips a clip that no longer exists.

- [ ] **Step 1: Write the failing tests** in `tests/test_own_clips.py`, on the fixture sermon (setup 20–21, answer 22–24; excluded 0–3):
  - `test_a_clip_is_made_from_the_transcript`: 27–32 with the title `"  My   pick "` has the transcript's text and cut points, title `"My pick"`, status `proposed`, `made_by` `person`.
  - `test_a_blank_title_uses_the_first_words`: at most 60 characters, ending at a whole word.
  - `test_the_same_checks_apply`: 18–21 stores the missing answer in `failed_check`; `approve` and `approve_anyway` are both refused.
  - `test_including_the_answer_works_on_it`: 18–21 becomes 18–24 and then approves.
  - `test_a_backwards_range_is_put_in_order`: 32, 27 gives 27–32.
  - `test_a_range_outside_the_sermon_is_refused`: −1 to 3 and 55 to 60; nothing is stored.
  - `test_making_it_twice_gives_one_clip`: also from two threads with their own sessions.
  - `test_a_clip_is_made_on_the_run_that_was_shown`: with a newer run on a shifted transcript, the older run's id gives the older run's sentences and text.
  - `test_a_run_of_another_sermon_or_a_failed_run_is_refused`.
  - `test_both_stay_visible`: the same range as a ranked clip gives two moments, neither folded, and the ranked clip's `found_in` is unchanged.
  - `test_undecided_ones_come_first_then_after_the_rest`.
  - `test_a_single_run_leaves_them_out`: the board and `churchclips export --run`.
  - `test_the_story_counts_only_the_finders_clips`.
  - `test_the_cut_list_says_who_made_it`.
  - `test_removing`: gone from the board; a finder's clip is refused and kept.
  - `test_a_removed_clip_doesnt_stop_the_vertical_job`.
  - `test_old_rows_are_the_finders`: upgrade from 0009.
  - `test_an_approved_one_can_teach_the_finder`: `select_examples` for another sermon includes it.
- [ ] **Step 2:** `uv run pytest tests/test_own_clips.py -q`. Expected: import error.
- [ ] **Step 3: Implement.** Follow the migration style of `0009`. Make the clip under `_one_at_a_time`, not a second lock.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Let a person make a clip from the transcript`.

### Task 2: Picking sentences on the page

**Files:** Create `web/routes/own_clips.py`, `web/templates/partials/clip_maker.html`, `web/templates/partials/clip_check.html`, `web/static/clipmaker.js`, `tests/test_clip_maker.py`. Modify `web/app.py` (router), `web/templates/review.html`, `web/templates/partials/candidate.html`, `web/static/app.css`.

**Consumes:** Task 1's functions; `cards_for`, `plain_reason`, `clock_length` from `web/cards.py`.

**Routes:**

| Route | Returns |
|---|---|
| `GET /sermons/{id}/clip-maker` | the transcript to pick from |
| `GET /sermons/{id}/clip-maker/check?run=&start=&end=` | length, problems, Play |
| `POST /sermons/{id}/clip-maker` (`run`, `start`, `end`, `title`) | a cleared picker with a message, and the new card placed first |
| `POST /candidates/{id}/remove` | nothing, and the `decided` trigger |

**What a person sees:**

```
[ Make your own clip ]

Click the first sentence, then the last.    Find [ forgiveness ] 2 of 7  ‹ ›   Close
00:05:53  First of all … ▓▓▓▓▓▓▓▓▓▓ selected sentences ▓▓▓▓▓▓▓▓▓▓
00:06:20  …
--------------------------------------------------------------------
34.2 s · sentences 60–66      ▶ Play
Raises something without the pastor's whole answer: …
You can still make it, then use Include the answer.
Title [ Leave empty to use the first words ]   [ Make this clip ]
```

- The button is at the top of the clip list, in the combined view only. With no finished run the page says `Find clips first. Then you can also make your own.`
- Sentences are real buttons in flowing paragraphs. A new paragraph starts after a pause of 1 second or more, or after 8 sentences, with its time in front.
- The first click sets one end, the second the other, a third starts over. Selected sentences have `aria-pressed="true"`.
- JavaScript only marks sentences and fills hidden fields, then fires a `picked` event on a small form. The form does the check with `hx-trigger="picked"` and `hx-sync="this:replace"`, so a slow old answer can't replace a newer one. The server works out every length and problem.
- Find ignores case and the kind of apostrophe, searches only this sermon's text in the browser, shows a count, and moves with Enter and the arrows.
- The bar with the length, title and button stays visible while the transcript scrolls.
- After making a clip: `Added to the top of your clips.` Making the same one again: `You already have that clip.` with a link to it, and no second card.
- A person's card has a `Yours` pill instead of the kind, and **Remove**, with the question `Remove this clip? Any captions you fixed on it go too. Files you've made stay.`
- New cards go in `<div id="own-clips">` at the start of the list, by an out-of-band swap, so nothing else on the page changes.

- [ ] **Step 1: Write the failing tests** through the real routes:
  - The transcript has every sentence once, in order, as a button with its number, and carries the run's id.
  - Paragraphs break at a 1 second pause and after 8 sentences.
  - Sentence text with `<script>` in it is escaped.
  - The check gives the same length the stored clip has after making it, plain reasons, and a `button.play` with the cut points; it stores nothing.
  - The check for 18–21 says the answer is missing and still offers Make this clip.
  - A backwards range is put in order; a range outside the sermon gives a plain message with status 200.
  - Making a clip returns an out-of-band card for `#own-clips` with `Yours`, `Remove` and no kind pill. Making it again returns the link and no out-of-band card.
  - With a newer run on a shifted transcript, posting the older run's id makes the clip the person saw.
  - Remove empties the card's `.moment`. For a finder's clip it says why not, and the finder's card has no Remove button.
  - No button in the single-run view; the message with no finished run; 404 for an unknown sermon.
- [ ] **Step 2:** Run them. Expected: 404s.
- [ ] **Step 3: Implement.** Reuse `review.js` for Play. Keep `clipmaker.js` to selecting and finding, with delegated listeners so it works after HTMX loads the transcript.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Pick sentences from the transcript to make a clip`.

### Task 3: Get a cold read

**Files:** Create `finder/clip_check.py`, `review/reread.py`, `web/routes/reread.py`, `web/templates/partials/reread.html`, `tests/test_reread.py`. Modify `finder/llm_finder.py`, `web/cards.py`, `web/app.py`, `web/templates/partials/candidate.html`.

**Produces:**

| Name | Returns |
|---|---|
| `clip_check.cold_read(provider, prompts, text, usage, raw)` | `ColdRead` |
| `clip_check.consistency(provider, prompts, gist, sermon_map, proposal, sentences, usage, raw)` | `Consistency` |
| `reread.reread(session, candidate_id, provider, prompts, sentences)` | `bool`: False if the clip changed meanwhile |
| `reread.reread_of(c)` | the stored `dict`, or None when it doesn't fit the clip's current range |

The first two move out of `LLMFinder._check_clip`, with their requests unchanged. `CandidateRow.reread` holds `range`, `provider`, `model`, `gist`, `standalone`, `hook`, `payoff`, `misread_risk`, `misread_reason`, `consistent`, `consistency_reason`.

**Rules:**

- The button is on a person's clips and on nudged ones. It uses the model and prompt versions in Settings.
- The finder's own scores, gist and `left_out` are never changed, so the story's counts stay true.
- The model is called outside the lock. The result is saved inside `editing()`, with the range that was read. If the clip has changed, it is kept but not shown, and the page says `The clip changed while it was being read. Get another cold read.`
- One model job at a time: while a sermon is being searched or added the page says `Wait for the search to finish, then try again.` While another cold read is running it says `Another clip is being read. Try again in a moment.`
- `GET /candidates/{id}/cold-read` is the progress address for `partials/job.html`. Progress and result replace only `<div id="reread-{id}">`, never the card.
- The provider is closed afterwards, also after an error. An error stores nothing.

**Copy:**

| When | Text |
|---|---|
| Button | `Get a cold read` |
| Beside it, when Settings uses Claude | `Claude reads this clip's text at Anthropic.` |
| Result | `Cold read: stands alone 4/5 · hook 3/5 · payoff 5/5`, then `A first-time listener hears: <gist>` |
| High misread risk | `Could be taken the wrong way: <reason>` |
| Not consistent | `May not match what the sermon says: <reason>` |
| The finder's read, on a nudged clip | `Cold read of the clip as it was found: …` |

- [ ] **Step 1: Write the failing tests** with the recorded provider:
  - The finder's requests for a full run are identical before and after the move (compare every system prompt and block).
  - The cold read request holds the clip's current text and nothing else from the sermon, for a nudged clip and a person's clip.
  - The result is stored with its range. Status, scores, gist and story counts don't change, even with a high misread risk.
  - A nudge hides the result and Reset brings it back.
  - A clip nudged while the provider is answering: the result isn't shown, and the message is.
  - Invalid JSON twice: the job fails with a plain message, nothing is stored, and the provider is closed.
  - Refused while a find, add or cold-read job runs, without calling the provider.
  - The button is absent on an untouched finder clip, and the route refuses it.
  - The Claude line shows only when Settings uses Claude.
  - Progress and result responses contain no `<article`.
- [ ] **Step 2:** Run them. Expected: import error.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Full test run passes, with `tests/test_finder.py` and `tests/test_parallel_checks.py` unchanged.
- [ ] **Step 5:** Commit: `Get a cold read of a clip you made or nudged`.

### Task 4: Docs, and a look at the real pages

**Files:** Modify `README.md`, `ROADMAP.md` (4.8 and the data model), `src/churchclips/CHANGELOG.md`.

- [ ] **Step 1:** Describe making, removing and cold-reading a clip in the README and changelog (`## Unreleased`), and `made_by` in the cut list.
- [ ] **Step 2:** Copy the data folder without exports to the scratchpad, point its audio paths at the copy, and serve it on a free port. Never run against the original.
- [ ] **Step 3:** In the browser, light and dark, 1280px and 375px: open a real transcript, find a word, pick a range in both directions, play it before saving, make it, approve it, download the cut list, remove it. Pick a range that misses an answer, and include the answer. Check that the keyboard alone works, and that a long transcript scrolls smoothly with the bar in view.
- [ ] **Step 4:** Get one real cold read with the built-in model, with a caption half typed on another card, and check the typing survives.
- [ ] **Step 5:** Run the three checks in CLAUDE.md. Commit: `Describe making your own clips`.
- [ ] **Step 6:** Check the original database is unchanged, then delete the copy.
