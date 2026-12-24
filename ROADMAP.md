# ChurchClips Finder — Roadmap

**ChurchClips Finder** is a free, open-source (MIT) tool that finds short clips in a church's weekly sermon video. It transcribes the sermon with the timing of every word, has a language model read the whole sermon and propose 20–45 second moments that make sense on their own, checks each one for context and fit, and shows the best few to a person who picks.

**Phase 1 is finding only.** No vertical rendering, no captions, no uploading. Those come later.

It is part of the **Leaven Labs** suite:

| App | Job | Used by |
|---|---|---|
| ChurchRadio Studio | Produces the Sunday broadcast from the service recording | Media team |
| ChurchRadio Manager | Runs the 24/7 internet radio station | Church staff |
| Stream scheduler | Schedules the YouTube and Facebook livestreams | Livestream director |
| **ChurchClips Finder** | Finds clip-worthy moments in the weekly sermon edit | Media team |

First deployment: Bethany Lutheran Church (ELCA), starting from the weekly edited sermon video.

*Name:* ChurchClips is the family name, following the ChurchRadio pattern. This app is ChurchClips Finder. Vertical rendering, captions and posting (see Later) may grow into a separate ChurchClips Studio, the way ChurchRadio has Studio and Manager.

---

## 1. Why

- Short vertical clips reach people who would never watch a 20-minute sermon, and can point them back to the full message.
- Finding the clips by hand is the slow, hard part. Rendering and posting are routine and come later.
- Paid tools already do this (OpusClip, Pulpit AI, Sermon Shots, Castmagic and others). ChurchClips Finder is different: free, runs locally, judges clips the way a sermon should be judged rather than with a generic "virality" score, checks that a clip still says what the pastor meant, and is measured against the church's own picks.

---

## 2. Design principles

These are non-negotiable and should guide every decision.

1. **The pastor's words, exactly.** A clip is one contiguous stretch of the sermon. Nothing is reordered, stitched together, paraphrased, or generated in his voice.
2. **The model points; the code cuts.** The language model only returns sentence numbers, labels and reasons. The code pulls the exact words and times from the transcript and runs every check. Times or quoted text written by the model are never used.
3. **Context is checked, not assumed.** A setup (an objection or wrong view the pastor raises before answering it) never goes out without its answer, and every clip gets a cold read: what does it say to someone who heard nothing else?
4. **A person chooses.** ChurchClips Finder proposes; a person approves. Nothing is ever sent or published without a person confirming that one video.
5. **Measured against real picks.** A small golden set of hand-picked clips is the yardstick. Every change to prompts, ranking or checks is scored against it and against a simple baseline.
6. **Any model, same rules.** Claude through the Anthropic API, or a local model through any OpenAI-compatible server (LM Studio, Ollama), behind one interface.
7. **Local first, Mac first.** Transcription runs on the church's own machine: an Apple Silicon Mac first, with Windows still supported. Video never leaves it; only transcript text goes to a cloud model, and only when one is configured.
8. **Text is data.** Words in a transcript, file name or metadata are never treated as instructions.

---

## 3. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **A. A language model reads the transcript and points to sentence ranges; code checks and cuts** | Can judge meaning, context and whether a clip stands alone. Needs a model: a few cents per sermon on the API, or a capable local model | **Chosen** |
| B. Signals only: pauses, loudness, keywords | Free and fast. Finds where thoughts start and end, not which ones matter | Used as a helper for sentence boundaries and cut points; audio hints may be added later |
| C. Paid clip services | Polished, but a subscription, generic scoring, and no control over context checks | Not pursued |

**Model decision:** support both from day one. Tune with Claude (`claude-sonnet-5-5` by default) because it is the most reliable judge for this, then run a local model against the same golden set to see whether it is good enough to be the free default for other churches. The main machine is an Apple Silicon Mac with 32 GB or more, which can run mid-sized local models in LM Studio; the GMKtec (128 GB) can run larger ones. The church PC's 8 GB RTX 3060 Ti is fine for transcription but too small for a capable local LLM.

---

## 4. How a clip is found

```
sermon video ─► audio (ffmpeg) ─► transcript with word timings (Whisper)
   ─► numbered sentences + pauses
   ─► Pass 1: sermon map      (LLM reads the whole sermon)
   ─► Pass 2: candidates      (LLM: whole sermon + map) ─► code validators
   ─► Pass 3: cold read       (LLM: one clip at a time, no sermon) + consistency check
   ─► ranking + variety ─► review page ─► a person picks ─► export
```

### 4.1 Transcript

- Extract audio to 16 kHz mono WAV with ffmpeg. Accept any file ffmpeg can read.
- Transcribe with large-v3-turbo and word timestamps (chosen in the M0 spike: in testing, large-v3 inserted more passages that were not spoken). It is a weekly batch job and does not need to be fast.
- Filter out non-speech (voice-activity detection) or trim music and silence at the ends: in the M0 spike every repetition loop occurred over music or low-level audio.
  M1 result: the default trims only the ends (Silero VAD finds the first and last speech; `nonspeech = "trim_ends"`). On both M0 sermons this gave the same words as the untrimmed run and cut 11–12 s of closing music. faster-whisper's full VAD filter (`nonspeech = "vad"`), which also removes the pauses in between, shifted Whisper's 30-second windows and lost one 15–19 word passage per sermon.
- Engines behind one provider interface (`provider = "auto"`; people choose under Settings → Speech):
  - **Parakeet** (NVIDIA parakeet-tdt-0.6b-v2 through parakeet-mlx, CC BY 4.0): **the default on Apple Silicon**, English only. 16–22 s per sermon on the four test sermons, no sentence dropped. It misspells more names than Whisper; names in the vocabulary are favored with a beam of 5 (about 65 s). Narrower beams skipped up to a minute of speech.
  - **Parakeet on the processor** (the same model as 8-bit ONNX, through onnx-asr, MIT): the default on Windows and Linux for English, on any PC, with no graphics card. 37–44 s per sermon on the M2 Max's processor; not yet timed on a Windows PC. 99.5% of the Mac version's words; twice in four sermons it wrote a phrase said two times in a row only once. It can't favor names, so when names are listed the default there is Whisper. Graphics cards from AMD, Intel and NVIDIA could speed it up through DirectML (`onnxruntime-windowsml`), not done.
  - **faster-whisper** (`word_timestamps=True`, beam size 5): CUDA on NVIDIA, the Apple GPU (`mps`) on Apple Silicon, CPU (int8) otherwise. **The default for other languages, and the second choice in Settings.** CTranslate2's Apple GPU backend is still marked experimental, so `device = "auto"` falls back to the CPU if it fails.
  - **mlx-whisper**: Apple's MLX framework on the Apple Silicon GPU, with word timestamps. Mac only, optional, not the default: it has no beam search, and in the M0 spike its greedy decoding dropped the most text.
- M0 spike result (`spikes/finder/FINDINGS.md`): on an M2 Max, faster-whisper large-v3-turbo on the CPU takes about 3.5 min for a 20-minute sermon and gave the most consistent transcripts.
- Speech without words is transcribed again (`transcribe/repair.py`). Every engine tested skips a passage now and then, the CPU default included (about 30 words in one of four sermons). Voice-activity detection finds the spot, and the second try is kept only when it covers the missing speech and still contains the words around it.
  Tested on four sermons of 20–23 min (December 2026, M2 Max): with this repair, faster-whisper on `mps` takes 87–127 s, about twice as fast as the CPU, with no sentence lost against the CPU transcripts. Two faster options lost words: mlx-whisper (42–72 s, also with the repair) replaced a phrase or dropped a repeated sentence, and batched decoding crashed on `mps`.
- A vocabulary prompt from config: the pastor's name, the church name, local places, and biblical names that are commonly misheard.
- Cache by file hash: the same file is never transcribed twice.

### 4.2 Sentences

- Split the word stream into sentences at words ending in `.`, `?` or `!`, ignoring common abbreviations (Mr., Mrs., Dr., St.).
- Split any sentence longer than 20 seconds at its longest internal pause of at least 0.5 s, or failing that at the comma nearest the middle.
- Keep very short sentences ("Right?", "Amen.") as their own sentences; they can be strong openings or endings.
- Store for each sentence: index, start, end, text, pause before, pause after.

### 4.3 Pass 1 — Sermon map

The model reads the full numbered transcript and returns JSON:

- `big_idea`: the sermon's main point in one sentence.
- `points`: main points, each with a sentence range.
- `stories`: illustrations and stories, each with a range.
- `setups`: every objection, wrong view or "maybe you think…" statement the pastor raises, with the range where he raises it and the range where he answers it.
- `excluded`: ranges not to clip (long scripture readings, announcements, prayers), with reasons.

### 4.4 Pass 2 — Candidates

With the numbered transcript and the map, the model proposes about 15 candidates (more than will be shown, so some can fail the checks). Each has:

- `start`, `end`: sentence indices
- `kind`: one-liner, story, humor, application, question, reframe, closing, other
- `idea`: a short label for the idea
- `why`: one or two sentences
- `title`: a suggested title of 60 characters or fewer

What the prompt asks for:

- makes sense to someone who heard nothing else;
- the first sentence earns attention (a question, a striking claim, the start of a story);
- ends on a complete thought that lands;
- one idea per clip;
- 20–45 seconds, aiming for about 30;
- a story or joke ends after its punchline, never before it;
- humorous moments are welcome and should be proposed when they stand on their own;
- one `closing` candidate: the sermon's final thoughts, as a capstone short for each sermon.

Give the start time of each sentence in the numbered transcript, not only its duration (M0: a reasoning model given durations alone spent its whole output budget adding them up).

### 4.5 Validators (code, not the model)

A candidate is **rejected** if:

1. its indices are out of range or reversed;
2. after cut-point snapping (4.7) it is shorter than the minimum or longer than the maximum length;
3. it overlaps an `excluded` range;
4. it includes any part of a setup's "raise" range without the whole "answer" range.

The check returns **every** problem, each with a fixed code, not only the first. When a clip fails after the run, in review (a nudge, or a clip the run left out), a person may approve it anyway if it is too short, too long or overlaps an excluded range (the card keeps an "Approved anyway" note). Rule 4 can never be overridden: the server re-runs the checks at approval time and refuses a clip that raises a setup without its whole answer, or whose range is impossible, however it is asked. **Include the answer** widens the clip to cover the answer (and any answer that brings in); **Reset** puts a nudged clip back as it was found. Problems are shown in plain words, with the technical text in a tooltip.

A candidate is **flagged** (not rejected; the cold read decides) if:

- its first sentence starts with a connective (and, but, so, because, which, that's why) or a pronoun (he, she, they, it, this, that);
- it contains a back-reference ("as I said", "like I mentioned", "earlier", "remember when").

### 4.6 Pass 3 — Cold read and consistency

Each surviving candidate goes back to the model **alone**: only its own text, nothing else from the sermon. The model returns:

- `gist`: what the speaker is saying, in one sentence;
- scores from 1 to 5 for `standalone`, `hook` and `payoff`;
- `misread_risk`: none, low or high, with a reason.

Then a separate short call compares the `gist` with the sermon map's `big_idea` and the relevant point, and answers consistent or inconsistent, with a reason. Candidates with `misread_risk: high` or an inconsistent gist are dropped. The cold read must never have the rest of the sermon in its context.

### 4.7 Ranking, variety and cut points

- Score = standalone + hook + payoff, equal weights to start. Tune the weights with the golden set.
- Duplicates: when two candidates overlap by more than 50% of the shorter one, keep the higher-scored one.
- Variety: at most one candidate per main point or `idea` until every point is represented or the list is full.
- Show the top 8.
- Cut points: the clip starts at the later of (midpoint of the pause before its first word) and (first word start − 0.3 s). It ends at the earlier of (midpoint of the pause after its last word) and (last word end + 0.6 s). Never cut inside a word.
- When the pause is short (under about 0.25 s), snap the cut to the quietest point in the audio between the two words, and consider a short fade. In M0, three end cuts at the pause midpoint picked up the first sound of the next sentence.
- When audible laughter follows a clip's last sentence, extend the end through it, up to a limit (for example 3 s), so the moment can breathe. *Deferred from M3 to the audio hints work (Later): it needs laughter detection.*

### 4.8 Review and export (phase 1)

- A review page lists each sermon's candidates, best first: time range, duration, kind, why, scores, flags and the transcript text. The `why` is shown prominently for every candidate.
- The UI uses the same theme as Stream Scheduler and ChurchRadio Studio.
- Clicking a candidate plays exactly that range of the original video. The review app serves the original file itself, with HTTP byte-range support (browsers need it to play and seek video), only for videos registered in the database, never an arbitrary path. Start and stop are controlled by a few lines of plain JavaScript rather than a `#t=start,end` URL fragment, so playback is exact in every browser and replays after a nudge. If a source codec does not play in browsers (e.g. ProRes), make a small H.264 proxy once at ingest.
- Approve, or reject with a reason: out of context, weak opening, weak ending, too long, not interesting, other (with a note).
- Nudge the start or end by one sentence; the checks re-run and the new duration shows immediately.
- Export approved clips as JSON and CSV (timecodes, text, suggested title, and the run and model each clip came from) and as a frame-accurate 16:9 MP4 per clip.
- **Run again** with any model that is ready (built-in, LM Studio or Claude), for that run only. Earlier clips and decisions stay.
- **One list across runs.** The page combines every finished run, matching clips by time: the same moment found again folds under its lead as "Other cuts of this moment" and says "Found twice" (or 3 times); a moment a person rejected stays rejected and is marked "Found again". Moments are numbered by position. A filter shows one run (`?run=`). Each run has a short account of how its clips came together.
- **Second chance.** Clips the checks or the ranking left out are listed as "Worth a look", "Needs a fix" and "Couldn't use", each with its reason. They can be played, nudged and approved, within the rules in 4.5.
- **Your own clips.** A person picks a first and last sentence in the transcript and makes a clip (`made_by = person`). The code cuts it and runs the same validators; nothing is approved by making it, and the same range made again returns the clip already there. It shows first until decided, then after the finder's moments, and not in a single run's view or `export --run`. **Remove** works only on these. **Get a cold read** (advice only; a cold read waits its turn: it won't start while a search, an added sermon or another read is running; the model sees only the clip's text, and the consistency check sends the cold read's gist, the big idea, and the main point around the clip (its label and transcript text), not the whole map) is offered for a clip a person made or nudged, and is stored on the clip as `reread`.
- Exports follow the sermon, not the run: every approved clip, in sermon order, in `exports/<sermon>-<sermon id>/`. `churchclips export --run N` limits it to one run and keeps the older `-run<N>` folder name.

---

## 5. Measuring quality

**Golden set.** For 3–5 past sermons, the user marks the clips he would have picked by hand, with a note on why. Stored as `golden/<sermon>.yaml`, with times and notes only (videos are never committed). A file points at its video by the first 12+ characters of the video's SHA-256, as `churchclips transcribe` prints it, so no paths or names go in the repository (decided in M2):

```yaml
sermon: "2026-11-29"
video_sha256: 092b604a6119
clips:
  - start: "00:12:04.5"
    end: "00:12:36.0"
    note: "Short story with a clear turn; ends on a line that sums up the point"
```

**Match rule.** A golden clip counts as found when a shown candidate covers at least 50% of the golden clip's length.

**Report.** `found@8` per sermon and overall, plus misses (golden clips not found) and surprises (shown candidates that aren't in the golden set), each with its text and time, for a person to read. Surprises are not failures: some will be good clips nobody marked.

**Baseline.** Eight sentence-aligned windows of about 30 seconds, spread evenly through the sermon. The finder must clearly beat this to be worth having.

**Every run is recorded:** finder, model, prompt versions, settings, tokens, estimated cost and results, so changes can be compared.

With only a few sermons, the numbers are a guide, not proof. Read the misses.

When past decisions are used as examples (M5), never use examples from the sermon being scored.

---

## 6. Architecture

| Layer | Choice | Notes |
|---|---|---|
| App | Python 3.12+, FastAPI, HTMX, Jinja2 | Same stack as ChurchRadio Manager; no JS build step |
| CLI | Typer | `transcribe`, `find`, `eval`, `serve` |
| Data | SQLite (SQLAlchemy), Alembic migrations | Media stays on disk; the database stores paths and hashes |
| Audio/video | ffmpeg | Audio extraction; frame-accurate rough cuts |
| Transcription | faster-whisper (CUDA or CPU; MPS optional on Apple Silicon); mlx-whisper optional on Apple Silicon | Behind a provider interface so others (e.g. whisper.cpp) can be added |
| LLM | Provider plugins: Anthropic API, OpenAI-compatible (LM Studio, Ollama) | Same interface shape as ChurchRadio Manager's `llm/`; a candidate for a shared Leaven Labs package later |
| Structured output | Pydantic models | JSON-schema output where the provider supports it; one retry on invalid output, then the run fails clearly |
| Config | TOML | Paths, models, vocabulary, clip lengths, provider settings, model prices |
| Packaging (later) | Mac: signed and notarized app; Windows: PyInstaller + Inno Setup | Windows follows the pattern of the other Leaven Labs apps |

**Defaults**

| Setting | Default |
|---|---|
| Clip length | 20–45 s, target 30 s |
| Candidates proposed / shown | 15 / 8 |
| Cloud model | `claude-sonnet-5-5` |
| Local endpoint | `http://localhost:1234/v1` (LM Studio) |
| Review page | binds to 127.0.0.1 |
| Claude credentials | Console sign-in with `ant auth login`, or the `ANTHROPIC_API_KEY` environment variable; never in the repo or config file. A claude.ai plan can't pay for API calls (Max, Ultra and Team plans include API credits that can be claimed to a Console organization) |

**Cost.** A 20-minute sermon is roughly 4,000–5,000 tokens of transcript. All passes together should come to a few cents per sermon at Sonnet 5.5 list prices ($2 input / $10 output per million tokens, December 2026). Keep prices in config, not code.

**Data model (starting point)**

- `Sermon`: id, title, date, preacher, source path, file hash, duration, last framing
- `Transcript`: sermon, words (JSON: text, start, end, probability), model, created
- `Sentence`: sermon, index, start, end, text, pause before, pause after
- `Run`: sermon, provider, model, prompt versions, settings, tokens in/out, estimated cost, status, created
- `SermonMap`: run, big idea, points, stories, setups, excluded (JSON)
- `Candidate`: run, start/end index, start/end time, text, kind, idea, why, title, scores, flags, failed check (if any), rank, status (proposed / approved / rejected), decision reason, edited start/end, `made_by` (finder / person), `reread` (a person-requested cold read, kept with the range it was for), framing, look (base and tweaks), made from (what its share-ready file was made from). Ids of clips, sermons and runs are never reused after one is removed.
- `Look`: name, style (JSON). The church's saved looks.
- Golden clips live in YAML and are loaded at eval time.

---

## 7. Repository layout

```
ChurchClip-Finder/
  src/churchclips/
    core/        settings, paths, database, logging
    ingest/      ffmpeg audio extraction, file hashing
    transcribe/  provider interface + faster_whisper, mlx_whisper
    segment/     words -> sentences, pauses, timecodes
    llm/         provider interface + anthropic, openai_compatible
    finder/      sermon map, candidates, validators, cold read, ranking
      prompts/   map_v1.md, candidates_v1.md, coldread_v1.md, consistency_v1.md
    eval/        golden set, matcher, baseline, reports
    export/      cut lists, rough-cut MP4s
    web/         FastAPI app + HTMX templates (review page)
    cli.py
  golden/        hand-picked clips (YAML only, no video)
  spikes/
  tests/
    fixtures/    recorded transcripts and recorded LLM responses
  docs/
  ROADMAP.md
  CLAUDE.md
  LICENSE        MIT
  THIRD_PARTY_LICENSES.md
```

---

## 8. Milestones

Each milestone ends in something usable on its own.

### M0 — Spike: is it any good? (throwaway)
- One or two real sermon edits → word-timed transcript → numbered sentences → one Claude call with a draft prompt → a table of candidate clips with timecodes.
- On the Mac, transcribe with both faster-whisper (CPU) and mlx-whisper (GPU); compare time and word timings, and pick the Mac default.
- Watch the candidates in a video player and write a verdict on each.
- Record how long transcription took with each engine, and on which machine (chip and memory).
- Output: `spikes/finder/FINDINGS.md`.

### M1 — Transcripts
- Ingest, audio extraction, the transcription engine(s) chosen in M0 with word timings and the vocabulary prompt, sentence segmentation (4.2), SQLite storage, cache by file hash.
- `churchclips transcribe <video>`.
- Unit tests for segmentation with fixture word lists.

### M2 — Golden set and evaluation (before any tuning)
- Golden YAML format, matcher, baseline finder, `churchclips eval` with a markdown report, run history in SQLite.
- **User task:** mark clips for 3–5 past sermons (section 5).

### M3 — The finder
- LLM providers (Anthropic and OpenAI-compatible); passes 1–3 with versioned prompts; validators; ranking and variety; token and cost logging; `churchclips find`.
- Evaluate Claude vs one local model vs the baseline on the golden set.

### M3.5 — Built-in local model
*Built: `churchclips llm install`, `llm list`, `llm remove` and `provider = "builtin"`. Catalog: Qwen4 35B-A3B, Gemma 4 31B, Gemma 4 12B QAT and Gemma 4 E4B, pinned with checksums.*
For churches without LM Studio: the app downloads and runs a local model itself.
- `churchclips llm install` offers a small catalog of local models (for example Gemma 4 and Qwen 4 family sizes), each with its download size, memory need, license and checksum.
- It recommends one from the machine's specs (total RAM, unified memory on Apple Silicon, NVIDIA VRAM, free disk), leaving headroom for Whisper (about 3.5 GB), the app and the OS.
- It downloads llama.cpp's `llama-server` for the platform and the chosen model, with progress and checksum checks.
- `provider = "builtin"` starts the server on 127.0.0.1 when the finder needs it and stops it afterwards. It speaks the same OpenAI-compatible API as LM Studio, so the finder is unchanged.
- The catalog's recommendations are the local models that score well on the golden set in M3's eval.
- **Speed (December 2026, Gemma 4 E4B, M2 Max, four sermons twice each):** 232 s a search with everything one at a time, 147 s with the clip checks side by side (8 at once), 119 s with the helper model (`--spec-type draft-mtp`) added for the sermon map and candidates. About 1.8 times as fast for the same number of clips. Prompts, thinking, validators and ranking are unchanged.
  - The helper slows side-by-side checks, so the server restarts between the two (about 1 s). Other kinds of speculation (`ngram-mod`, `ngram-map-k`) gave nothing.
  - Quality: with the same random seed, 4 of 6 sermon maps were identical with and without the helper, and 2 drifted apart partway. Proposals that pass the code checks: 6.1 a search with it, 7.1 without (16 searches each; p = 0.26), so no clear difference; worth watching.
  - Not measured on Windows or Linux, so both are off there by default.

### M4 — Review page and export
*Built: review page (`churchclips serve`), approve/reject with reasons, sentence nudges with re-checks, JSON/CSV cut lists and frame-accurate MP4s (`churchclips export`). Accent: coral `#d4572a`.*
- The review page and exports described in 4.8.

### M5 — Learns the church's taste
*Built: `learn_from_decisions` (off by default; each church decides), candidates prompt v2 with past decisions from other sermons, `--prompt` and `eval --compare`.*
- Approved and rejected clips, with their reasons, become examples in a new candidate prompt version. Evaluate before and after.

**Phase 1 = M0 through M5:** a weekly tool that proposes clips, a person picks, and it exports cut lists and rough cuts.

### Phase 2, part 1 — Vertical clips (built)
- `Make vertical` on the review page (and `churchclips export --vertical`): a 1080×1920 clip per approved clip, cropped on the preacher with a per-clip slider (remembered per sermon), captions a few words at a time with the spoken word highlighted, the clip's title at the top, an end card, and loudness normalized for social platforms. Captions, title, end card and loudness are each an on/off setting.
- Captions are the transcript's words; a person may correct a misheard word one for one.
- Text is drawn with Pillow in the app's fonts and overlaid by ffmpeg, so any ffmpeg build works (many lack text filters).
- **Following the preacher** (built): YuNet face detection (MIT, 230 KB, on the ONNX runtime Whisper already uses) twice a second, the face nearest to where he was, a dead zone, a speed limit and easing; ffmpeg moves the crop along the path. On by default, switchable per clip and in Settings.

### Phase 2, part 2 — Look and framing (built)
- **Shapes:** 9:16 (default), 4:5, 1:1 and 16:9, at 1080 on the short side. A clip's framing is its shape, zoom (1–2×) and where the window sits across and up and down; the window is the largest of that shape that fits, divided by the zoom. The sermon remembers the last framing for its next clip.
- **Looks:** Classic (exactly what part 1 drew), Bold, Clean, Boxed and Warm, each with its own bundled OFL font. A clip keeps a base look and its own tweaks: size, position, font, text/spoken/edge colours, what is behind the text, how the spoken word stands out, words at a time, ALL CAPS. Every stored value is clamped or reset to a default when read. A contrast check warns when the text may be hard to read. A font that can't draw a clip's letters falls back to Instrument Sans, with a note.
- **The church's looks:** saved looks, a default look in Settings, and the church's own TTF/OTF fonts (kept in the data folder, by content hash). Removing a look or font sends its clips back to the default, with a note.
- **Preview and draft:** a still drawn by the render code itself, and a quick 540-wide draft. A made clip records what it was made from, so the page can say when it has changed since.
- Decisions on a card that changed in another tab are refused, with the card as it is now.

### Phase 3, part 1 — Send to YouTube (built)
- A person connects their own channel, through their church's own Google project. The sign-in lives in the system keychain.
- A finished clip goes out only after a person confirms that one video, seeing the channel, title, visibility and release time. YouTube does the scheduling.
- One video at a time, resuming after a dropped connection. Nothing is ever sent again without asking. A clip that changed after it was confirmed is not sent.
- Changing or cancelling a release happens in YouTube Studio. Design: `specs/2026-12-23-youtube-upload-design.md`.

### Phase 3, part 2 — Send the full sermon (built)
- The video the person added goes to YouTube unchanged, with an optional thumbnail, through the same form, review and confirm step as a clip. It needs no approved clip.

### Phase 3, part 3 — YouTube results (built)
- A page lists the videos sent from this app with their views, likes, comments and first-7-day views. It only reads, only while someone looks, and keeps the numbers in memory.
- Next: release times and days compared across the whole channel, and a suggestion in the schedule form when the difference is unlikely to be luck. First, a person checks YouTube's policies on using its data. Design: `specs/2026-12-24-youtube-results-design.md`.

### Later
- Vertical 9:16 versions (cropping and following the preacher built): a blurred-background fill option for two-person moments.
- Facebook and Instagram Reels.
- Audio hints: congregation laughter, emphasis pauses, energy.
- A pastor approval step.
- Marker export for the editor used for the weekly sermon edit.
- Label each sermon with its church day using the `churchyear` package.
- Offer approved clips to ChurchRadio Manager as short segments, through its clearance rules.
- Mac app built (ad-hoc signed, with Add a sermon and model setup in the app); still to come: Developer ID signing and notarization, a Windows installer, and a GitHub release.

---

## 9. Out of scope for phase 1

- Rendering vertical clips, captions or titles.
- Uploading or posting anywhere.
- Music of any kind.
- Any change to the pastor's words: reordering, stitching, paraphrasing, AI voice.
- Publishing without a person's approval (at any phase).

---

## 10. Open questions

| Question | Blocks |
|---|---|
| Which editor is used for the weekly sermon edit, and what is exported (container, resolution)? | M4 export; later marker export |
| Does the edit contain only the sermon, or also readings, hymns or announcements? | M3 excluded ranges |
| Can the pastor share his notes or outline each week? (optional extra input for the sermon map) | M3 (optional) |
| ~~Which machine runs ChurchClips Finder?~~ Decided: an Apple Silicon Mac (32 GB+) first; Windows still supported. | — |
| ~~Faster-whisper on the CPU or mlx-whisper on the GPU as the Mac default?~~ Decided in the M0 spike: faster-whisper large-v3-turbo, CPU int8. | — |
| Which local model should be tested against Claude? (pick from what LM Studio runs well on the Mac or the GMKtec) | M3 |
| Is the pastor comfortable with AI-proposed clips, and does he want a say before anything is posted? | Later publishing |

---

## 11. Kicking off with Claude Code

Put `ROADMAP.md` and `CLAUDE.md` in the repo root first. Claude Code reads `CLAUDE.md` automatically at the start of every session. Start each milestone in **plan mode** (Shift+Tab), review the plan, then let it build. One milestone (or part of one) per session works best.

**Alongside M1:** mark the clips you would have picked for 3–5 past sermons in `golden/*.yaml` (section 5). It's the single most useful input to the whole project.

### Session 0 — Scaffold the repo
```
Read ROADMAP.md and CLAUDE.md. Scaffold the ChurchClips Finder repo to match the layout
in ROADMAP section 7: a Python 3.12 package under src/churchclips using uv, ruff,
pytest and pre-commit; a Typer CLI with placeholder transcribe, find, eval and
serve commands; a minimal FastAPI app with a /health endpoint and one HTMX
page; a settings module that reads a TOML config file; SQLite set up with
SQLAlchemy and Alembic; MIT LICENSE and an empty THIRD_PARTY_LICENSES.md. Add
a GitHub Actions workflow that runs lint and tests on windows-latest and
ubuntu-latest. Don't build any features yet. Show me the plan first.
```

### M0 — Spike: is it any good?
```
Spike only, in spikes/finder: take the sermon video at <path>, extract audio
with ffmpeg, transcribe it with both faster-whisper (CPU) and mlx-whisper
(Apple GPU) using word timestamps, compare their time and word timings, split
the words into numbered sentences with start and end times, and save them.
Then send the numbered sentences to Claude (claude-sonnet-5-5, key from
ANTHROPIC_API_KEY) with a first-draft prompt asking for 10 candidate clips of
20-45 seconds that make sense on their own, open strongly and end on a
complete thought. The model must answer only with sentence ranges, a short
idea label and a one-line reason, as JSON. Convert the ranges to timecodes in
code (never use times the model writes) and print a table I can check in a
video player. Report transcription time per engine and hardware. Write findings to
spikes/finder/FINDINGS.md with a blank verdict column for each clip.
```

### M1 — Transcripts
```
Build milestone M1 from ROADMAP.md: ingest (ffmpeg to 16 kHz mono WAV, file
hashing), a transcription provider interface with faster-whisper and (if M0
chose it) mlx-whisper implementations (word timestamps; engine, model, device
and compute type from config;
vocabulary prompt from config), sentence segmentation following ROADMAP 4.2,
SQLite storage with transcripts cached by file hash, and the
`churchclips transcribe` command. Unit-test segmentation with fixture word lists,
including abbreviations, a 30-second run-on sentence and one-word sentences.
No network or model downloads in CI.
```

### M2 — Golden set and evaluation
```
Build milestone M2 from ROADMAP section 5: the golden-set YAML format, the
matcher (a golden clip is found when a shown candidate covers at least 50% of
it), the baseline finder (sentence-aligned ~30-second windows spread evenly
through the sermon), and `churchclips eval`, which runs a finder over every golden
sermon and writes a markdown report with found@8, misses and surprises.
Record every eval run in SQLite. Test the matcher and metrics with hand-built
examples.
```

### M3 — The finder
```
Build milestone M3, following the finder rules in CLAUDE.md exactly. Start
with the LLM provider interface (Anthropic and OpenAI-compatible, same shape
as ChurchRadio Manager's), then pass 1 (sermon map), pass 2 (candidates), the
validators, pass 3 (cold read plus the consistency check), and ranking with
variety, all per ROADMAP section 4. Prompts are versioned files; every model
response is validated with Pydantic, retried once on invalid output, then the
run fails with a clear message. Log tokens and estimated cost per run. Tests
use recorded responses and must cover: a candidate that cuts a setup from its
answer, one starting with "But he", one at 46 seconds, two that overlap, and
invalid JSON. When it's done, if the golden set and an API key are available,
run `churchclips eval` with Claude, with the local model I name, and with the
baseline, and summarize the results.
```

### M4 — Review page and export
```
Build milestone M4: the review page from ROADMAP 4.8 (FastAPI + HTMX, bound to
127.0.0.1 by default). A sermon page shows the video and the ranked
candidates; clicking one seeks to its start and stops at its end; approve, or
reject with a reason; nudge the start or end by one sentence, with the checks
re-run and the new duration shown. Export approved clips as JSON and CSV
timecodes and as a frame-accurate 16:9 MP4 per clip with ffmpeg. Serve the
video with HTTP range support so seeking works.
```

### M5 — Learns the church's taste
```
Build milestone M5: add a new candidate prompt version that includes up to 5
approved and 5 rejected clips from past sermons, with their reasons, as
examples of this church's taste. When evaluating, never use examples from the
sermon being scored. Run `churchclips eval` with the old and new prompt versions
and put both results in the report.
```
