# Part 3: Look and Framing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A church gives its clips its own look (fonts, colors, size, position, highlight) and frames each clip as it wants (shape, zoom, position), and sees exactly what it will get before making it.

**Architecture:** A `Look` (Pydantic) describes every caption, title and end-card choice. Built-in looks live in code, saved ones in a `looks` table; a clip stores which look it uses plus its own tweaks. A `Framing` (shape, zoom, x, y) replaces the single crop slider. The existing Pillow drawing and ffmpeg command take both, so the preview is drawn by the same code as the finished clip. A fingerprint of everything that shapes a file tells whether it is out of date.

**Tech Stack:** Python 3.12, Pillow, ffmpeg, SQLAlchemy, Alembic, FastAPI, Jinja2, HTMX, plain JavaScript, pytest. No new Python dependencies.

**Spec:** `specs/2026-12-17-next-release-design.md`, Part 3 (3.1 to 3.3), "Data" and "Testing". Also two items left from part 2's final review, in Task 1.

## Global Constraints

- CLAUDE.md applies in full. Captions are the transcript's own words; a look changes how they are drawn, never which words. "ALL CAPS" is drawing only: stored words and corrections don't change.
- **Classic** draws exactly what 0.0.1 draws: same pixels for captions, title and end card at 9:16.
- Existing clips render as before until a person changes their look or framing.
- Bundled fonts are under the SIL Open Font License, each with its license file and a line in `THIRD_PARTY_LICENSES.md`.
- Video stays local. Nothing about looks or framing goes to a model.
- Migrations are additive or rebuild a table with every row kept; tested from 0010.
- No network or model downloads in tests. Nothing from a real sermon in the repo.
- Page text is plain English, works at 375px wide, and in light and dark. Nothing reloads or replaces what a person is typing, except the part they acted on.
- Every change to a clip goes through `editing()` in `review/service.py`.
- Each commit: `uv run ruff check . && uv run ruff format --check . && uv run pytest -q` passes.

## Review Focus

1. A source video narrower than the chosen shape (a phone video, 1080×1920): the window is the largest that fits, never stretched (Task 2).
2. A saved look is deleted, or the church's default changes, while clips use it: those clips fall back to the default and say so; files already made say "Changed since you made it" (Tasks 3, 4).
3. A caption word with a letter the chosen font lacks (for example "ñ" or "ł"): that clip uses Instrument Sans throughout and says so, never a box (Task 3).
4. Zoom with "follow the speaker" on: the window follows at the zoomed width and stays inside the frame (Task 2).
5. Two preview requests overlap while a person drags: only the newest answer is shown (Task 5).

## Files

| File | Job |
|---|---|
| `vertical/looks.py` (new) | `Look`, built-in looks, resolving a clip's look |
| `vertical/fonts.py` (new) | bundled and own fonts, missing-letter check |
| `vertical/framing.py` | shapes, zoom, window position |
| `vertical/draw.py` | captions, title and end card from a `Look` and an output size |
| `vertical/captions.py` | words per caption and line limits from a `Look` |
| `vertical/render.py`, `vertical/service.py`, `vertical/tracking.py` | render any shape; fingerprint |
| `vertical/preview.py` (new) | still preview and draft clip |
| `core/models.py`, migration `0011_look_and_framing.py` | looks table, clip look and framing, made-from record, lasting ids |
| `web/routes/vertical.py`, `web/routes/looks.py` (new) | routes |
| `web/templates/partials/vertical.html`, `.../look_editor.html` (new), `settings.html` | pages |
| `web/static/framing.js` (new) | drag and keyboard framing, preview requests |
| `web/static/fonts/` | new font files and licenses |

Paths are under `src/churchclips/` unless they start with `tests/`.

---

### Task 1: Lasting ids, and no approval from an outdated tab

**Files:** Create migration `0011_look_and_framing.py` (started here, extended in later tasks), tests in `tests/test_database.py`, `tests/test_overlapping_actions.py`. Modify `core/models.py`, `review/service.py`, `web/routes/actions.py`, `web/templates/partials/candidate.html`.

**Rules:**
- `sermons` and `runs` use AUTOINCREMENT, as `candidates` does since 0010, so a removed sermon's or run's id is never given again. Rebuild them the way 0010 rebuilt `candidates` (foreign keys off for the rebuild, the risky part in one transaction). Every row, column, default and foreign key survives in both directions. Comments in the model say a later rebuild must ask for AUTOINCREMENT again, and a test fails if it doesn't.
- Approve, approve anyway, reject, include the answer and Reset send the range the card showed (`shown_start`, `shown_end`). If the clip's current range differs, nothing changes and the card is redrawn with `This clip changed in another tab. Here it is now.` Nudge already works from the current range and is unchanged. A request without the fields acts as now.

- [ ] **Step 1: Write the failing tests:**
  - upgrade a 0010 database with rows in every table and compare every value; downgrade and compare again; foreign keys still cascade from sermons to runs to candidates;
  - remove the newest sermon, add one: it gets a new id; the same for runs;
  - a clip nudged in one session, then approved with the old shown range: refused with the message, still proposed;
  - approving with the current range works; without the fields, works.
- [ ] **Step 2:** Run them. Expected: failures on the ids and the message.
- [ ] **Step 3: Implement.** Copy the shape of `0010_own_clips.py`. Leave a place in 0011 for the later tasks' columns, or add them in this task's migration and fill them later: one migration for part 3.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Never reuse a sermon's or run's id, and refuse decisions made on an outdated card`.

### Task 2: Shapes, zoom and position

**Files:** Modify `vertical/framing.py`, `vertical/render.py`, `vertical/service.py`, `vertical/tracking.py`, `export/cutlist.py` (`clip_filename`), `core/models.py`, the 0011 migration. Test: `tests/test_framing.py` (new), `tests/test_vertical.py`, `tests/test_tracking.py`.

**Produces:**

| Name | What |
|---|---|
| `SHAPES` | `{"9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080), "16:9": (1920, 1080)}` |
| `Framing` (frozen dataclass) | `shape: str = "9:16"`, `zoom: float = 1.0` (1.0 to 2.0), `x: float = 0.5`, `y: float = 0.5` (window centre, 0 to 1 of the frame) |
| `window_for(source_w, source_h, f: Framing) -> Crop` | `Crop(width, height, x, y)`: the largest window of the shape that fits, divided by zoom, centred on (x, y), kept inside the frame, all even numbers |
| `enlargement(source_w, source_h, f) -> float` | output width ÷ window width |
| `framing_of(c) -> Framing` | the clip's, else the sermon's last, else the default; `crop_x` of older rows becomes `x` |
| `fingerprint(clip: VerticalClip, settings) -> str` | a short hash of everything that shapes the file |

**Rules:**
- New columns: `candidates.framing` (JSON), `candidates.made_from` (JSON: file name and fingerprint), `sermons.last_framing` (JSON). `crop_x` and `last_crop_x` stay and are read as a fallback; new saves write `framing`.
- The ffmpeg command crops `width:height:x:y` and scales to the shape's size. "Follow the speaker" moves x only, at the zoomed width; y stays. It is off when the window is as wide as the frame. The track's key includes the window width, so a zoom or shape change works it out again.
- File names: `01-title.mp4` for 9:16 as now; other shapes add the shape: `01-title-4x5.mp4`, `01-title-1x1.mp4`, `01-title-16x9.mp4`.
- After a clip is made, `made_from` records its file and fingerprint. The card's "Made:" note uses it: the file it names and, when the fingerprint no longer matches, `Changed since you made it`. A clip made before this release shows no note until it is made again.
- A "soft" warning when `enlargement` is above 2.5: `This will look soft: the picture is enlarged {n}×.` (one decimal).
- Default framing for a new clip: the sermon's last framing, as the slider does today.

- [ ] **Step 1: Write the failing tests:**
  - `window_for` for every shape on 1920×1080, 1280×720, 3840×2160, 1080×1920 and 1440×1080 sources, at zoom 1, 1.5 and 2, with x and y at 0, 0.5 and 1: right aspect (within one pixel), inside the frame, even numbers, never larger than the frame;
  - a 1080×1920 source at 9:16 uses the whole frame; at 16:9 a 1080×608 window, centred on y;
  - enlargement of 9:16 at zoom 1 on 1920×1080 is about 1.78;
  - `framing_of` falls back from clip to sermon to default, and reads an old `crop_x`;
  - the command for 4:5 at zoom 1.5 crops and scales to 1080×1350; with a track, the sendcmd x positions use the zoomed width and stay inside the frame;
  - file names for each shape; the fingerprint changes with each input (times, framing, words, title, look, the vertical settings) and not with anything else;
  - "Made:" shows the recorded file, and "Changed since you made it" after a framing change;
  - with ffmpeg on the machine, a real 4:5 render from a generated test video is 1080×1350.
- [ ] **Step 2:** Run them. Expected: import errors.
- [ ] **Step 3: Implement.** Keep `crop_for` until nothing calls it, then remove it.
- [ ] **Step 4:** Full test run passes, with today's 9:16 tests unchanged.
- [ ] **Step 5:** Commit: `Frame clips in four shapes, with zoom and height`.

### Task 3: Looks

**Files:** Create `vertical/looks.py`, `vertical/fonts.py`, `tests/test_looks.py`, `tests/legacy_draw.py` (a frozen copy of today's `draw.py`). Modify `vertical/draw.py`, `vertical/captions.py`, `vertical/render.py`, `web/static/fonts/`, `THIRD_PARTY_LICENSES.md`.

**Fonts:** Montserrat, Anton, Bebas Neue, Lora and Atkinson Hyperlegible Next, from the `ofl/` folders of the google/fonts repository on GitHub, each with its `OFL.txt`. Check each license file says SIL Open Font License 1.1 before adding it, and swap any that doesn't for a similar OFL font. Subset each to Latin and Latin Extended (for example with a one-off `uvx --from fonttools pyftsubset`, not a new dependency), as woff2 like the two fonts already there. Note the source, version and subsetting in `THIRD_PARTY_LICENSES.md`. **Downloading these files needs the user's approval first; the controller has it before this task starts.**

**Produces:**

```python
class Look(BaseModel):  # frozen; every field has a default equal to Classic
    font: str = "instrument-sans"  # a bundled font's key, or "own:<sha256 prefix>"
    weight: int = 700
    size: int = 100  # percent of Classic's size, 60 to 160
    text: str = "#ffffff"
    spoken: str = "#f08a5d"  # the spoken word
    edge: str = "#0c0e12"  # outline, or the box's colour
    behind: Literal["outline", "box", "soft-box", "none"] = "outline"
    highlight: Literal["color", "pill", "pop", "none"] = "color"
    words: int = 4  # 1 to 4 at a time
    position: float = 0.70  # caption centre, share of the height
    caps: bool = False
```

| Name | What |
|---|---|
| `BUILT_IN` | `{"classic": Look(), "bold": …, "clean": …, "boxed": …, "warm": …}` with names `Classic`, `Bold`, `Clean`, `Boxed`, `Warm` |
| `fonts.available() -> list[FontChoice]` | bundled fonts and the church's own, with names |
| `fonts.covers(font_key, text) -> bool` | whether the font has every letter of `text` |
| `draw.caption(words, active, look, size)`, `draw.title(text, look, size)`, `draw.end_card(line1, line2, look, size)` | pictures for any output size |

**Rules:**
- **Before changing `draw.py`,** copy it unchanged to `tests/legacy_draw.py`, and test that Classic gives the same pixels as the copy for captions (two states), title and end card, on the same machine. Saved pictures would differ between Mac, Windows and Linux, which draw text slightly differently. Classic's caption size stays 84 px at 1080×1920. Other shapes scale text by the shorter side ÷ 1080.
- Built-in looks keep within these rules. **Bold:** Anton, white, the spoken word yellow `#ffd23f`, size 120, outline. **Clean:** Montserrat 600, white, no outline, a soft shadow box, highlight none. **Boxed:** Atkinson Hyperlegible Next, black on a white box, the spoken word in a coral pill. **Warm:** Lora 700, cream `#fff4e0`, the spoken word `#f2a65a`, soft box. The builder may tune colours for contrast; Classic is fixed.
- "pop" reserves the larger word's space so nothing moves. "pill" draws a rounded box behind the spoken word.
- Captions never exceed two lines. `chunks()` takes the look's word limit and measures with the look's font and size, so bigger text shows fewer words at a time.
- At 9:16 and 4:5, `position` is limited to 0.45 to 0.80 of the height, out of the buttons Shorts and Reels draw over; other shapes allow 0.15 to 0.90.
- A clip whose words a font can't show is drawn in Instrument Sans throughout, with the look's other choices kept, and `font_missing` is set for the page.
- The title and end card use the look's font and colours. Classic keeps today's title band and end card.
- A low-contrast warning (WCAG contrast below 3:1) is a value the page can show: `contrast(look) -> float`.

- [ ] **Step 1: Copy today's drawing code** to `tests/legacy_draw.py`, with a note at the top that it must never change, and commit it alone: `Keep a copy of today's caption drawing to compare with`.
- [ ] **Step 2: Write the failing tests:**
  - Classic draws the same pixels as `tests/legacy_draw.py`;
  - each built-in look draws at every shape without error, and its text stays inside the frame and inside two lines with a long four-word caption;
  - "pop" puts every other word in the same place as "color";
  - "caps" draws capitals while `CaptionState.words` keep their case;
  - `words=1` gives one word per picture; size 160 gives fewer words per line than size 60;
  - `position` is clamped per shape;
  - a word with "ł" in a font without it falls back for the whole clip;
  - `contrast` of white on white is 1, of Classic about 15.
- [ ] **Step 3: Implement.** Keep `CaptionState` and `states()` the source of timing; only drawing and chunking take the look.
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Draw captions, titles and end cards in a choice of looks`.

### Task 4: Saved looks and the church's own font

**Files:** Create `web/routes/looks.py`, `tests/test_saved_looks.py`. Modify `core/models.py` (`LookRow`), the 0011 migration, `core/settings.py` (`vertical.look`), `web/routes/settings_page.py`, `web/templates/settings.html`, `vertical/fonts.py`, `vertical/looks.py`, `web/app.py`.

**Rules:**
- Table `looks`: `id` (AUTOINCREMENT), `name` (unique, up to 40 characters), `style` (JSON of a `Look`), `created_at`.
- `vertical.look` in settings: `"classic"` by default, a built-in key, or `"saved:<id>"`. A missing saved look reads as Classic, and the page says `Your default look was removed; using Classic.`
- A clip stores `candidates.look` (JSON): `{"base": "classic" | "saved:<id>" | null, "tweaks": {...}}`; null base means the church's default. `look_of(c, settings, session) -> tuple[Look, str | None]` gives the look and a note when its base is gone (`The look this clip used was removed; it uses your default now.`).
- Settings page, card **Caption look**: the default look as radio buttons with a small sample picture each, saved looks with Rename and Delete (with a question naming how many clips use it), and **Add your own font**.
- **Own font:** a TTF or OTF file chosen in a file field, up to 10 MB, copied to `data/fonts/<sha256>.ttf|otf` and kept only if Pillow can open it and draw "Aa". The name is the font's family name, or the file name. The page says `Use only fonts your church has the right to use.` Removing it asks first, and clips using it fall back to Instrument Sans with a note.
- Saving a look from a clip (Task 5) names it; a name already taken gets ` 2`, ` 3`.

- [ ] **Step 1: Write the failing tests:** save, rename, delete; the default set and read back; a deleted default; a clip whose base was deleted; an own font kept, a text file refused, an 11 MB file refused, a font that can't draw "Aa" refused; the same file twice kept once; names escaped on the page; the settings page at 375px has no table wider than the screen (check the markup uses the existing wrapping classes).
- [ ] **Step 2:** Run them. Expected: 404s and import errors.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Save looks for your church, and add your own font`.

### Task 5: The clip's look and framing, with a preview

**Files:** Create `vertical/preview.py`, `web/templates/partials/look_editor.html`, `web/static/framing.js`, `tests/test_preview.py`. Modify `web/routes/vertical.py`, `web/templates/partials/vertical.html`, `web/static/review.js` (remove the old slider code), `web/static/app.css`, `web/templates/partials/export_panel.html`.

**Produces:**

| Route | Returns |
|---|---|
| `GET /candidates/{id}/preview.jpg?` look and framing fields | a still of the finished clip at 540 px wide: the clip's frame cropped, with its first caption, and the title when on; nothing saved |
| `POST /candidates/{id}/look` | saves look tweaks or a base; the section redrawn |
| `POST /candidates/{id}/framing` | saves framing; the section redrawn |
| `POST /candidates/{id}/look/save-as` (`name`) | a saved look from this clip's look |
| `POST /candidates/{id}/draft` | a job making a 540-wide draft with the same command; its progress, then a `<video>` |

**What a person sees** (the section is renamed **Share-ready clip**):

```
Shape  (•) 9:16  ( ) 4:5  ( ) 1:1  ( ) 16:9
┌────────────── frame from the clip ──────────────┐   ┌─ preview ─┐
│        ┌──────────┐ drag me                     │   │  caption  │
│        │  window  │                             │   │           │
│        └──────────┘                             │   └───────────┘
└─────────────────────────────────────────────────┘   [ Play a draft ]
Zoom ──●───────  1.3×      Height ───●──   [ Reset framing ]
☑ Follow the speaker as they move
Look  [ Classic ▾ ]   Size ──●──  Position ──●──
      Font, colours, behind the text, spoken word, words at a time, ALL CAPS  ▸ More
[ Save as our look ]                      This will look soft: …
Title on screen [            ]   Caption words [ … ]
[ Make it ]   Made: 01-title.mp4 · Changed since you made it
```

**Rules:**
- The window is dragged with the mouse or a finger (pointer events) and moved with the arrow keys when focused (Shift for bigger steps). The zoom, height and position sliders do the same for keyboard use. The window's size follows shape and zoom.
- Changing a control updates the preview within half a second (requests debounced, `hx-sync` replace), and saves when the person lets go (`change`), never while dragging. Only the newest preview answer is shown.
- The preview is drawn by `draw.py` on the clip's real frame, at 540 px wide, so it matches the finished clip.
- **Play a draft** makes a 540×960 (or the shape at 540 wide) clip through the same `build_command` with a fast encoder setting, kept in `data/previews/`, one per clip, replaced each time. It runs as a job; the section shows its progress, then plays it. It isn't counted as an export.
- **More** shows every `Look` field. A tweak applies to this clip only until **Save as our look**.
- The low-contrast warning, the missing-letter note and the soft-picture warning show beside the preview.
- `Make it` (was "Make vertical") and the export panel's `Make share-ready clips` (was "Make vertical clips") use each clip's own shape and look.
- The vertical settings' title, end card and loudness switches stay as they are.

- [ ] **Step 1: Write the failing tests:**
  - the preview is a JPEG of the shape at 540 px wide, changes with each field, stores nothing, and refuses values out of range with 422;
  - saving framing and look goes through `editing()` and changes `made_from`'s fingerprint match;
  - a draft job makes a file in `data/previews/`, replacing the clip's last one; two draft requests for one clip give one job;
  - the section is renamed, has no `crop_x` slider left, and keyboard-only markup: the window has `tabindex="0"` and an accessible name, every slider a label;
  - "Save as our look" makes a saved look that another clip can choose;
  - the older crop slider's saved `crop_x` still frames a clip made before this release.
- [ ] **Step 2:** Run them. Expected: 404s.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Full test run passes.
- [ ] **Step 5:** Commit: `Choose each clip's shape, framing and look, with a live preview`.

### Task 6: Docs, and real clips

**Files:** Modify `README.md`, `ROADMAP.md` (phase 2 and data model), `src/churchclips/CHANGELOG.md`.

- [ ] **Step 1:** Describe looks, saved looks, your own font, shapes, zoom, the preview and the draft, in plain words.
- [ ] **Step 2:** On a copy of the real data folder, served on a free port: make one real clip in each shape and each built-in look, and one with an own font. Check each file's size, length and audio with ffprobe, and look at a frame of each against its preview.
- [ ] **Step 3:** In the browser, light and dark, 1280px and 375px, mouse and keyboard only: drag the window, zoom, change the look, save it as the church's, delete it, play a draft, make the clip, see "Changed since you made it" after a change.
- [ ] **Step 4:** Run the three checks in CLAUDE.md. Commit: `Describe looks and framing`.
- [ ] **Step 5:** Check the original database is unchanged, then delete the copy.
