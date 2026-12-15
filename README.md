# ChurchClips Finder

Finds short, self-contained clips in a church's weekly sermon video, for a person to review and pick. Part of Leaven Labs. MIT licensed.

See [ROADMAP.md](ROADMAP.md) for the plan and [CLAUDE.md](CLAUDE.md) for the working rules.

## The Mac app

**ChurchClips Finder.app** runs everything in its own window, with no terminal: add
this week's sermon, review the clips, make vertical versions, and choose the model on
the Settings page. Build it on an Apple Silicon Mac:

```
packaging/build_ffmpeg_mac.sh build/ffmpeg-mac            # once, about 5 minutes
uv run --group build --extra app python packaging/build_mac.py
```

That makes `dist/ChurchClips Finder.app` and `dist/ChurchClips-Finder-macOS.dmg`. Open
the disk image and drag the app to Applications. It is signed ad hoc (no Apple Developer
account), so the **first** time, right-click it and choose **Open**, then **Open** again
(or allow it under System Settings → Privacy & Security). After that it opens normally.

- **Its own ffmpeg:** an LGPL build of ffmpeg 7.1.1 from the unchanged sources, inside
  the app (Contents/Resources/ffmpeg, with its license). It has no x264 (GPL), so
  clips are encoded with Apple's VideoToolbox; an ffmpeg with x264 (Homebrew) is
  used with x264 when you run the commands below instead.
- **Your data stays where it is:** `~/Movies/ChurchClips`, the same folder the commands
  use. Whisper downloads its model (about 1.6 GB) on the first transcription; a
  built-in model for finding clips is installed from Settings.
- **Only this computer:** the window talks to a private server on 127.0.0.1. Its log is
  `~/Library/Logs/ChurchClips Finder.log`.
- `uv run --extra app churchclips app` opens the same window from a checkout.

## Getting started

Built for an Apple Silicon Mac first; Windows is supported too. Needs
[uv](https://docs.astral.sh/uv/) and, from milestone M1, ffmpeg. On a Mac:
`brew install uv ffmpeg`.

```
uv sync
uv run pre-commit install
cp churchclips.example.toml churchclips.toml       # Windows: copy; then edit
uv run churchclips --help
uv run churchclips transcribe "path/to/sermon.mp4"  # word-timed transcript + sentences
uv run churchclips serve                            # http://127.0.0.1:8000
uv run pytest
uv run ruff check .
```

Claude is reached with your Anthropic Console sign-in or an API key, never with
anything in the config file: see "Finding clips" below.

## Transcribing

`churchclips transcribe` extracts the audio with ffmpeg, transcribes it with
faster-whisper (large-v3-turbo, CPU int8, beam size 5, music and silence
trimmed from the ends by voice-activity detection) and
stores the words and numbered sentences in SQLite under `data/`. A file is
cached by its SHA-256, so the same video is never transcribed twice (`--force`
does it again). The first run downloads the Whisper model (about 1.6 GB).

Settings live under `[transcribe]` in the config file: put the pastor's name,
the church name, local places and often-misheard biblical names in
`vocabulary`. On an Apple Silicon Mac, `device = "mps"` uses the GPU through
CTranslate2's experimental backend, and `provider = "mlx_whisper"` uses
mlx-whisper after `uv sync --extra mlx`. Neither is the default: see
`spikes/finder/FINDINGS.md`.

## Measuring

`churchclips eval` scores a finder against the golden set: the clips you would
have picked by hand, marked on the golden set page of `churchclips serve` (open `/golden`; it is not in the menu, since only development uses it).
It reports found@8, misses and surprises under the data folder's `reports/`.
The baseline (evenly spread ~30-second windows) is the bar the finder must clear.
The golden set stays on this computer; see [golden/README.md](golden/README.md).

## Finding clips

```
uv run churchclips llm check                       # can the model be reached? (free)
uv run churchclips find "path/to/sermon.mp4"       # or the sermon's hash
uv run churchclips eval --finder llm                # score it against the golden set
```

`find` runs three passes over the stored transcript: a sermon map, about 15
candidate clips, and a cold read of each clip on its own text only. Code cuts
each clip from the transcript, rejects ones that break the rules (length,
excluded parts, a setup without its answer), drops ones a first-time listener
could misread, and shows the best 8. Every run, with its tokens and estimated
cost, is kept in the database.

**Claude.** The default model is `claude-sonnet-5-5`, a few cents per sermon.
You need an Anthropic Console account, which is separate from a claude.ai plan
and billed for API use. A claude.ai subscription can't pay for API calls from
other apps; Max, Ultra and Team plans include monthly API credits that you can
claim for a Console organization (claude.ai → Settings → Billing). Sign in once,
in your own terminal:

```
brew install anthropics/tap/ant
ant auth login
```

The app finds that sign-in by itself; no key to create or paste. An
`ANTHROPIC_API_KEY` environment variable works too and takes precedence. If you
also use Claude Code and it warns that its own login is expiring, run `/login`
there first, or it may switch to this Console sign-in and bill that organization.

Refusal fallback is on: if Claude declines a request for policy reasons, the API
retries it on its default fallback model (`refusal_fallback = false` under
`[llm.anthropic]` turns this off).

**A local model.** Any OpenAI-compatible server works, such as LM Studio:
set `provider = "openai_compatible"` and the model name under
`[llm.openai_compatible]`, or pass `--provider openai_compatible --model NAME`.
Nothing leaves the building. Reasoning models need a large output budget
(`max_tokens = 64000` by default, a ceiling the model rarely reaches), so load the
model in LM Studio with a context length of at least 80k.

**The built-in model.** Without LM Studio, the app can download and run a local
model itself:

```
uv run churchclips llm install       # recommends a model for this computer, then downloads it
uv run churchclips llm list          # what's installed
uv run churchclips llm remove ID     # free the disk space again
```

`llm install` looks at the computer's memory (shared GPU memory on Apple
Silicon, or an NVIDIA card's), keeps about 8 GB free for the system, Whisper and
the app, and recommends the best model that fits: Qwen4 35B-A3B (needs a 64 GB
machine), Gemma 4 31B, Gemma 4 12B or Gemma 4 E4B. It asks before downloading
llama.cpp's `llama-server` and the model (5-36 GB, checksums verified) to the
app-data folder, then shows the two config lines that switch the finder to it
(`provider = "builtin"`). The server runs only while the finder needs it, on
127.0.0.1.

## Adding a sermon from the page

**Add a sermon** on the sermon list shows the videos in Movies (Videos on Windows) that
aren't added yet. **Add** transcribes the video and finds its clips with the model chosen
on the Settings page, with progress on the page; then **Review it** opens the clips.
If no model is set up yet, the transcript is kept and the page says what to set up.

## Reviewing and exporting

```
uv run churchclips serve                 # http://127.0.0.1:8000
uv run churchclips export "path/to/sermon.mp4" --mp4
```

The review page lists each sermon's candidates, best first, with why each one
works, its cold-read scores, any flags, and its transcript. **Play** plays exactly
that range of the original video. **Approve**, or **Reject** with a reason. Move
a clip's start or end by one sentence: the checks run again at once, and a clip
that fails one (too long, a setup without its answer) can't be approved until
it's fixed. Export the approved clips as a JSON or CSV cut list, or as one
frame-accurate MP4 per clip (`data/exports/`). Videos browsers can't play, such
as ProRes, get a small preview copy made once. Nothing is posted anywhere.

The page answers only on 127.0.0.1 and refuses requests made by other web sites.

## Learning the church's taste

The finder can learn what your team picks from the approvals and rejections you
make on the review page. **It's off unless you turn it on**, and your decisions
never leave this computer. To turn it on, add this to `churchclips.toml`:

```
[finder]
learn_from_decisions = true
```

New runs then show the model up to 5 clips you approved and 5 you rejected, with
your reasons, from **other** sermons (never the one being worked on). The
sermon list says whether learning is on, and each run on the review page says
whether it used your past decisions.

To measure whether it helps, score both ways on the golden set:

```
uv run churchclips eval --finder llm --compare candidates=v2
```

This writes one report with both results side by side. (Under the hood,
learning uses version 2 of the candidates prompt; `--prompt candidates=v2`
tries it for a single run.)

## Vertical clips

For Shorts and Reels: open an approved clip's **Vertical clip (9:16)** section on
the review page. With **Follow the speaker** on (the default), the window
moves with them as they walk: the app finds their face twice a second and pans
calmly, with a dead zone and a speed limit; a start, middle and end preview shows
where it goes. Slide the window onto the speaker where the clip begins (the position is remembered
for the next clip of that sermon), or switch following off to hold it still, check the title and the caption words, and
press **Make vertical**, or **Make vertical clips** for all approved clips. Each
is a 1080×1920 MP4 in the export folder's `vertical/`, with captions a few words
at a time (the spoken word highlighted), the title at the top, an end card, and
the volume evened out. Each of those can be turned off on the Settings page,
where the end card's text is set too. Captions are the transcript's own words:
you can fix a misheard word, one for one. From the command line:
`uv run churchclips export "path/to/sermon.mp4" --vertical`. Nothing is posted
anywhere.

## Settings

The review app's **Settings** page (`churchclips serve`, then Settings) changes the
everyday options: the shortest, target and longest clip length, whether the
finder learns from your decisions, and the vertical clips' captions, title and
end card. It saves them in `churchclips.toml` in the
data folder (`~/Movies/ChurchClips/` on a Mac), which every command reads
automatically, keeping anything else you've put in that file. A
`churchclips.toml` in the folder you run a command from, `CHURCHCLIPS_CONFIG`,
or `--config` take precedence. Everything else (models, providers, folders) is
in that file too: see `churchclips.example.toml`.

## Where things are kept

Everything the app makes (the database, audio, finder runs, reports and exports)
goes in `ChurchClips` in your Movies folder on a Mac, or Videos on Windows, next
to the sermon videos. Set `data_dir` under `[paths]` to keep it elsewhere.
Built-in models live in the app-data folder instead, because they are large.

Status: M1 (transcripts), M2 (golden set and evaluation), M3 (the finder), M3.5
(built-in local model), M4 (review page and export) and M5 (learning the
church's taste) built. The v1/v2 comparison waits for the golden set.
