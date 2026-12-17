# Next release: better review, your church's look, your own clips

Status: **approved on 2026-12-17.** Nothing here is built yet.

Marks used below: **[Asked]** the user asked for it or decided it. **[Proposed]** a call made
while writing this; change any of them.

This file is in `specs/`, not `docs/`, because `docs/` is the public website.

## Why

The app is free, but it should be the best at what it does, good enough that no church has a
reason to pay for another service [Asked]. Today a person can't easily try again with another
model, rescue a rejected clip, make clips look like their church, or reframe a shot.

## What's in it

| Part | What a person gets |
|---|---|
| 1. Review | Run again with any model, one clip list across runs, second chances, "How it came together" |
| 2. Your own clips | Pick sentences from the transcript and make a clip |
| 3. Look and framing | Caption looks, zoom, shapes, exact preview |

Each part is its own pull request, in that order. Part 2 builds on part 1's
clip list; part 3 changes only the vertical clips.

**Not in this release:** searching every sermon, scripture on screen, pastor approval, folder
watching, laughter detection, posting, translated captions, logos, blurred backgrounds.

**What would make it a failure:** decisions lost or hidden after a re-run; a clip that makes the
pastor appear to say the opposite of what he meant; a preview that doesn't match the finished
video; a review page that feels like a video editor.

## Rules that still hold

CLAUDE.md applies in full. In particular:

- Captions stay the transcript's own words. Looks change appearance only. "ALL CAPS" is a
  drawing style; the stored words don't change.
- Prompts, ranking and validators decide the same things as before, so no eval change is
  expected. If building this changes what any of them decides, run `churchclips eval`.
- Transcript text goes to Claude only when a person picks Claude. The picker says so.

---

## Part 1: Review

### 1.1 Run again

**Today:** "Find clips again" is folded away and always uses the model in Settings.

**New:** a visible **Run again** button by the run details. It opens a model picker:

```
Run again with
 (•) Gemma 4 E4B       on this computer · used last time
 ( ) Gemma 4 12B       on this computer
 ( ) LM Studio: <name> on your network
 ( ) Claude            sends the transcript's text to Anthropic · about $0.04 last time
 [ Run again ]  Your earlier clips and decisions stay.
```

- It lists only models that are ready: downloaded built-in models, models LM Studio offers, and
  Claude when signed in. A link leads to AI models to add more. [Proposed]
- The choice is for this run only. It doesn't change Settings. [Proposed]
- Claude's cost is shown only when an earlier Claude run on this sermon recorded one. [Proposed]
- The list loads after the page, because checking LM Studio and the Claude sign-in can take
  several seconds.
- The transcript is reused; only the AI passes run again. One run per sermon at a time, as now.
- The server checks the submitted choice against the same list.

**Will the same model find the same clips?** Expect overlap, not a match. No random seed or
temperature is set, so answers vary. The page says: "Each run reads the sermon fresh, so expect
some of the same clips and some new ones."

### 1.2 One clip list across runs

**Approaches**

| Way | Trade-off |
|---|---|
| **A. Combine runs when the page is shown** | Stored runs stay as they were; no data to convert. The grouping rule needs care. **Picked [Proposed]** |
| B. A new "clip" table that runs feed into | Cleaner long term, but every existing decision must be converted |
| C. Copy decisions into the newest run | Simple, but duplicates decisions and breaks when a person undoes one |

**How it works**

- The list covers every finished run, whichever transcript it used. Clips are matched by time,
  because sentence numbers can differ between transcripts.
- Two clips from different runs are the same moment when they overlap by more than half of the
  shorter one. That's the finder's existing duplicate rule.
- Every clip a person has approved or rejected gets its own card and never folds under another.
  An undecided clip folds under the first lead it matches: approved, then rejected, then the
  newest run's. Other versions fold underneath as "Other cuts of this moment" and can be played,
  nudged and approved. Versions are always compared with the lead, never chained.
- A moment the person rejected stays rejected when a later run finds it again. It is marked
  "Found again" and can be undone.
- **Found twice** (or 3 times) appears when that many runs each showed a clip matching the one on the
  card. Nudging it or deciding on it doesn't change its count.
- Order: clips the newest run showed, in its order, then moments only earlier runs showed, by
  their rank there. Scores from different models aren't compared. [Proposed]
- A filter shows a single run. Old `?run=` links open that view.

**Exports follow the sermon, not the run.** The cut list, MP4s and vertical clips include every
approved clip in the list, in sermon order. They go to `exports/<sermon>-<sermon id>/`. Existing
`-run<id>` folders are left alone. `churchclips export` does the same; `--run` still limits it
to one run and keeps the old folder name. The sermon list's counts use the combined list.

### 1.3 Second chance

Replaces the folded "other candidates" list. **[Asked]** Clips that raise an objection without
the pastor's whole answer stay blocked, with an **Include the answer** button.

| Why it was left out | What a person can do |
|---|---|
| Cold read, inconsistent, duplicate, or not in the top shown | Approve as usual (already possible) |
| Too short or too long | Nudge, or **Approve anyway** |
| In a section marked not to clip | Nudge, or **Approve anyway** |
| Raises an objection without its whole answer | **Blocked.** Include the answer, or nudge |
| The model's sentence numbers were impossible | Not playable; listed with the reason only |

- Grouped by "Worth a look" (first row), "Needs a fix" and "Couldn't use". Each clip says why in
  plain words, and can be played.
- **Approve anyway** asks once, naming the problem, and the card keeps an "Approved anyway: too
  long (52 s)" note. Nudging the clip clears that approval, as it does today.
- **Include the answer** stretches the clip from its current sentences to cover the whole answer.
  If that reaches another objection, it includes that answer too. The clip stays one unbroken
  range. If the result is too long, the length row applies. If it crosses an excluded section,
  that row applies.
- **All failures count, not only the first.** Today the check stops at the first problem, so a
  clip that is too long *and* cuts the answer reports only the length. The check must return
  every problem, each with a fixed code, and approval must refuse while the answer problem is
  among them.
- The server enforces this by running the checks at approval time. It never relies on the
  button being hidden or on the stored message text.
- A clip is checked against the sermon map of the run that proposed it.

### 1.4 How it came together

A card on the sermon page:

```
HOW IT CAME TOGETHER
Listened to 21 minutes in 22 seconds     57× faster than sitting through it
Read the whole sermon in 41 seconds      and found its big idea
Went looking for moments, 38 seconds     15 proposed
Gave 11 clips a cold read, 40 seconds    as if hearing them for the first time
Kept the best 8
```

(Example numbers.) The sentences are fixed templates filled with real figures. No model writes
them. The run filter switches which run is shown. "Tokens" never appears; cost appears in the run
details when known.

- Save times for: preparing the audio, transcribing, the sermon map, proposing clips, checking
  clips, and choosing. A retry counts toward its step.
- A step's time is the clock time a person waited. Clip checks run side by side, so their separate
  times must not be added up.
- Model downloads are timed separately and left out. Today the first transcription with a speech
  model includes its download.
- **Older sermons:** the reading and proposing times can be recovered from the answer files the
  app already keeps, and the checking time from what remains of the run's total (shown as
  "about"). Lines without data are left out. The "faster" claim is skipped for the oldest
  transcript of each speech model, since it may include a download.

---

## Part 2: Make your own clip

A **Make your own clip** button opens the sermon's transcript on the review page.

- Click a first and last sentence. The selection lights up with its length, and any problem, as
  it changes. Play works before saving. A find box searches this sermon's text.
- The person types a title, or the first words of the clip are used. The kind is "other" and the
  reason reads "Chosen by you".
- Same cut points, flags and checks as any other clip, including the blocked rule above. Making a
  clip doesn't approve it. [Proposed]
- It joins the same list, marked "Yours", and shows first until decided. If it's the same moment
  as a finder clip, both stay visible.
- It needs one finished run, because the checks use the sermon map. Before that, the button says
  to find clips first.
- **Get a cold read** is an optional button on these clips and on nudged ones. It runs the
  existing cold read and consistency check with the model chosen in Settings. The result is
  advice; it never changes the clip's status. The cold read sees only the clip's own words.

Stored as a candidate on the newest finished run, marked as made by a person. The "kept the best"
numbers and the finder's record of that run ignore it. Its approval can teach the finder the
church's taste when that setting is on.

---

## Part 3: Look and framing

### 3.1 Caption looks

A **look** is a saved set of choices:

| Choice | Options |
|---|---|
| Font | Instrument Sans and Fraunces (now), plus Montserrat, Anton, Bebas Neue, Lora and Atkinson Hyperlegible; or your own TTF/OTF file |
| Size | Slider, about 60% to 160% of today's |
| Colors | Text, spoken word, outline or box |
| Behind the text | Outline and shadow (now), solid box, soft box, none |
| Spoken word | Color (now), pill, pop (slightly larger), none |
| Words at a time | 1, 2, 3 or 4 (now) |
| Position | High, middle, low (now), with fine adjustment |
| Letters | As spoken (now), or ALL CAPS |

- Built-in looks: **Classic** (exactly today's), **Bold**, **Clean**, **Boxed** and **Warm**. They
  can't be changed, only copied.
- **Save as our look** stores one under a name and can make it the church's default. A clip can
  use another look or its own tweaks without changing the saved one.
- The look's font and colors also apply to the title and end card.
- "Pop" reserves its space so the other words don't jump.
- Captions never exceed two lines. Larger sizes show fewer words at a time.
- Position keeps captions out of the bottom and side areas that Shorts and Reels cover with
  buttons. [Proposed]
- If text and background are hard to tell apart, the page warns and still allows it.
- Bundled fonts must be under the SIL Open Font License, with their license files and an entry in
  THIRD_PARTY_LICENSES.md. Check each before adding it; swap any that doesn't qualify.
- Your own font is copied into the data folder and must open as a font, 10 MB at most. The page
  says to use fonts the church has the right to use. If a font lacks a letter that a clip needs,
  that clip uses Instrument Sans throughout and says so.

### 3.2 Framing

- **Shapes:** 9:16 (default), 4:5, 1:1 and 16:9, at 1080×1920, 1080×1350, 1080×1080 and
  1920×1080.
- **Zoom:** 1× to 2×. Drag the window on the frame to place it; sliders do the same for keyboard
  use. Reset returns to the default.
- **Sharpness:** from 1080p video, the 9:16 window is already enlarged about 1.8×. The page says
  "This will look soft" when the enlargement passes 2.5×, based on the video's real size.
- Following the speaker still works: the window follows side to side at the chosen zoom and stays
  at the chosen height. It's off when the window is as wide as the video.
- The saved path must be worked out again when zoom or shape changes.
- A new clip starts with the framing last used for that sermon, as the slider does now.
- The window is the largest of its shape that fits the video. Today a video narrower than 9:16
  would be stretched; this fixes that.
- Captions, title and end card are laid out for each shape.
- Files for shapes other than 9:16 get the shape in their name, such as `01-title-4x5.mp4`, so one
  shape doesn't overwrite another.
- The section is renamed from "Vertical clip (9:16)" to **Share-ready clip**.

### 3.3 Preview

**Approaches**

| Way | Trade-off |
|---|---|
| A. Imitate captions in the browser | Instant, but drifts from the finished video |
| **B. The app draws the preview with the same code as the finished clip** | Exact, with a short wait per change. **Picked [Proposed]** |
| C. Make the full video each time | Exact, but slow |

- A still of the real frame updates as choices change, with one of the clip's own captions on it.
- **Play a draft** makes a small, quick version with the same code, including movement and timing.
- When the look, framing, title or words change after a clip was made, its card says "Changed
  since you made it".

---

## Data

Alembic migrations, all additive. Existing rows keep working, and existing clips render the same
as before.

- Runs and transcripts: step times.
- Candidates: made by a person or the finder; which problems were approved anyway; framing (shape,
  zoom, position); look and tweaks; what the last finished file was made from.
- Sermons: last framing used.
- A new table of saved looks.

## Testing

Beyond CLAUDE.md's list, unit tests cover:

- a clip that is too long and also cuts the answer: approval refused, including by a direct
  request to the server;
- Include the answer when the answer comes later, earlier, or leads to a second objection;
- combining runs: same moment, two approved versions, a rejected moment found again, a newer
  transcript with different sentence numbers, three clips that overlap in a chain;
- exports that include approvals from two runs;
- step times with clip checks running side by side, and recovery from old answer files;
- Classic producing the same caption picture as today;
- crop sizes for every shape, zoom, and narrow or tall source videos;
- a font that won't open, and one missing a needed letter.

Before each pull request: the checks in CLAUDE.md, plus a look at the real pages on a **copy** of
the data folder. Nothing from a real sermon goes in the repo.

## Docs to update while building

ROADMAP (phase 2 and Later), README, CHANGELOG. CLAUDE.md rule 3 should gain a sentence saying
which checks a person may override and that the setup → answer rule is not one of them.

## Left to the builder

Module layout, exact wording and spacing, preset colors, and how the preview is requested.
