# ChurchClips Finder

Finds short, self-contained clips in a church's weekly sermon video, for a person to review and pick. Part of Leaven Labs. MIT licensed.

See [ROADMAP.md](ROADMAP.md) for the plan and [CLAUDE.md](CLAUDE.md) for the working rules.

## The app (Mac and Windows)

**ChurchClips Finder** runs everything in its own window, with no terminal: add this week's
sermon (drag it onto the window), review the clips, make share-ready versions, and choose the
model in Settings. Download it from the
[Releases](https://github.com/Leaven-Labs/ChurchClip-Finder/releases) page:

- **Mac** (Apple Silicon, macOS 14 or later): `ChurchClips-Finder-macOS.dmg`. Drag the app to
  Applications. It is not yet signed by Apple, so the **first** time, right-click it and choose
  **Open**, then **Open** again (or allow it under System Settings → Privacy & Security).
- **Windows** (10 or 11, 64-bit): `ChurchClips-Finder-Setup.exe`. Windows may warn that the
  publisher is unknown: choose **More info → Run anyway**.

The app tells you when a new version is out (it reads the public list of releases on GitHub
at most once a day; turn it off in Settings). **What's new** is in the sidebar, and in
[CHANGELOG.md](src/churchclips/CHANGELOG.md).

- **Its own ffmpeg:** an LGPL build of ffmpeg 7.1.1 from the unchanged sources, inside the app
  with its license. With no x264 (GPL), clips are encoded with Apple's VideoToolbox on a Mac
  and Windows' Media Foundation (or Cisco's OpenH264 where Media Foundation is missing).
- **Your data stays where it is:** `Movies/ChurchClips` on a Mac, `Videos\ChurchClips` on
  Windows. The speech model downloads on the first transcription (Parakeet: about 2.5 GB on
  a Mac, 0.7 GB on Windows); a built-in model for finding clips is installed from Settings.
  Uninstalling keeps your data.
- **Only this computer:** the window talks to a private server on 127.0.0.1.
- `uv run --extra app churchclips app` opens the same window from a checkout;
  `--selftest` (on the installed program) checks it without opening a window.

### Making a release

1. Set the version in `pyproject.toml` and `src/churchclips/__init__.py`, and add its section
   to `src/churchclips/CHANGELOG.md`.
2. Run the **Release** workflow on GitHub (Actions → Release → Run workflow) with the tag, e.g.
   `v0.0.0-alpha`. It builds the Windows installer and the Mac disk image, installs each and
   runs the self-test, and puts both on a **draft** release.
3. Try both from the draft. To build the Mac one yourself, on an Apple Silicon Mac:
   `packaging/build_ffmpeg_mac.sh build/ffmpeg-mac` (once), then
   `uv run --group build --extra app python packaging/build_mac.py`.
4. Check the draft and press **Publish**.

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

`churchclips transcribe` extracts the audio with ffmpeg and transcribes it on this
computer. With the `parakeet` extra (the Mac and Windows apps have it;
`uv sync --extra parakeet`), that is NVIDIA's Parakeet, English only: about 20 seconds for a
20-minute sermon on an M2 Max. On Windows and Linux it runs on the processor, with no graphics
card needed, and can't use the names in `vocabulary`; if you list some, the default there is
Whisper. Without the extra, or with
`provider = "faster_whisper"`, it is
faster-whisper (large-v3-turbo, beam size 5, music and silence trimmed from the
ends by voice-activity detection). Either way it transcribes any spot again where
there is speech but no words, and stores the words and numbered sentences in SQLite under `data/`. A file is
cached by its SHA-256, so the same video is never transcribed twice (`--force`
does it again). The first run downloads the model (Parakeet 2.5 GB on a Mac, 0.7 GB elsewhere; Whisper 1.6 GB).

Choose the model and list names under **Settings → Speech**, or under `[transcribe]`
in the config file: put the pastor's name,
the church name, local places and often-misheard biblical names in
`vocabulary`. List names only: with everyday words on the list, Parakeet hears them
where they weren't said, and any list makes it about three times slower. For
Whisper, `device = "auto"` uses an NVIDIA GPU or the Apple GPU when there is
one, else the CPU; if the Apple GPU fails, it carries on with the CPU.
`provider = "mlx_whisper"` (after `uv sync --extra mlx`) is faster still but
loses words, so it is not the default.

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

On Apple Silicon the Gemma models check several clips at the same time, and Gemma 4
E4B comes with a small helper model (99 MB): it guesses the next words, and Gemma
accepts or replaces each guess, so Gemma still chooses every word. Together they take
a search from about 4 minutes to about 2. If you installed Gemma 4 E4B before this,
press **Add speed-up** on the AI models page, or run `llm install gemma-4-e4b` again.
Other computers check one clip at a time; set `parallel` under `[llm.builtin]` to try more.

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
that range of the original video; click a word in the transcript to play from
there to the clip's end. **Approve**, or **Reject** with a reason. Move
a clip's start or end by one sentence: the checks run again at once, and a clip
that fails one says why, in plain words (Second chance, below, covers what you can
do about it). Export the approved clips as a JSON or CSV cut list, or as one
frame-accurate MP4 per clip (`data/exports/`). Videos browsers can't play, such
as ProRes, get a small preview copy made once. Exporting sends nothing anywhere.

**Run again.** The button by the run details lists the models that are ready (built-in,
LM Studio, Claude) and runs the finder once more with the one you pick, for that run only. Your
earlier clips and decisions stay. Each run reads the sermon fresh, so expect some of the same
clips and some new ones.

**One list of clips.** The review page combines every finished run, matching clips by time. A
moment found by more than one run is shown once ("Found twice"), with the other cuts folded
under it; a moment you rejected stays rejected ("Found again"). Choose **Show** to see a single
run. The sermon page also says how a run's clips came together.

**Second chance.** Clips the checks or the ranking left out are listed under "Worth a look",
"Needs a fix" and "Couldn't use", each with its reason in plain words. You can play, nudge and
approve the first two groups; a "Couldn't use" clip is listed with its reason only. A clip
that is too short, too long or in a part marked not to clip can be approved anyway after one
question. A clip that raises something without the pastor's whole answer can't:
press **Include the answer** (it says how long the clip will become), or nudge it. **Reset**
takes a nudged clip back to how it was found.

**Make your own clip.** Press **Make your own clip** on the review page to see the transcript.
Click the first sentence, then the last (either way round). **Find** jumps to a word. The page
shows how long the clip would be and any problem the checks find, in plain words, and **Play**
lets you hear it before you save. Give it a title, or leave the title empty to use its first
words, then press **Make this clip**. It goes to the top of your clips with a **Yours** label.
The words and times come from the transcript, and the same checks apply as for the finder's
clips, including the pastor's whole answer. Making a clip approves nothing: you still
approve it. Making the same range again shows the clip you already have. **Remove** takes
out a clip you made (a finder's clip can't be removed), with any captions you fixed on it.
Your clips stay at the top until you approve or reject them, then sit after the finder's
clips. They aren't shown when you look at a single run, and `churchclips export --run`
leaves them out.

**Get a cold read.** On a clip you made, or one whose start or end you nudged, **Get a cold
read** has the model hear the clip as a first-time listener and say whether it stands on its
own and fits the sermon. It is advice only: it never approves, rejects or changes the clip,
and the finder's own scores stay as they were. A cold read waits its turn: it won't start
while a search, an added sermon or another read is running. With Claude as the model, the
clip's text, the sermon's main idea and the part around it are sent to Anthropic; the page
says so beside the button. No video is sent.

If a button or page fails, a short message appears at the bottom of the page. **Close**
puts it away.

Exports follow the sermon, not the run: the cut list and clips include every approved clip, in
sermon order, in `data/exports/<sermon>-<id>/`. Each clip in the cut list says which run and
model it came from, and `made_by` says whether the finder or a person made it.
`churchclips export "path/to/sermon.mp4" --run 3` exports only that run's clips, into the
older `-run3` folder. The CSV opens correctly in Excel on Windows (it has a byte order mark).

The page answers only on 127.0.0.1 and refuses requests made by other web sites.

## Learning the church's taste

The finder can learn what your team picks from the approvals and rejections you
make on the review page. **It's off unless you turn it on.** Your decisions are kept
on this computer. If Claude finds your clips, up to 5 clips you approved, and 5 you
rejected with your reasons, are sent to Anthropic as examples. To turn it on, add this to
`churchclips.toml`:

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

## Share-ready clips

For Shorts, Reels and other posts: open an approved clip's **Share-ready clip** section on
the review page.

- **Shape:** 9:16 (the default), 4:5, 1:1 or 16:9.
- **Framing:** drag the window over the video, or move it with the arrow keys (Shift for
  bigger steps). **Zoom** goes in up to twice as close, and **Height** moves the window up
  and down when zoomed. A note says when zooming in this far will look soft. **Reset
  framing** goes back to the whole picture. The framing is remembered for the next clip of
  that sermon.
- **Follow the speaker** (on by default): the window moves with them as they walk. The app
  finds their face twice a second and pans calmly, with a dead zone and a speed limit; a
  start, middle and end preview shows where it goes.
- **Look:** how the captions, title and end card are drawn. Classic is what earlier versions
  made. Bold, Clean, Boxed and Warm each have their own font and colors. Under the look
  you can change the size, the position, the font, the text, spoken-word and outline
  colors, what sits behind the text (outline, a box, a soft box or nothing), how the
  spoken word stands out (color, a pill, a pop or not at all), how many words show at a
  time, and ALL CAPS. A note says when the text may be hard to read. **Save as our look**
  keeps it under a name for every clip.
- **Preview:** the picture beside the controls is drawn by the same code as the finished
  clip. **Play a draft** makes a quick moving version to check before making the
  real one.

Check the title and the caption words, then press **Make it**, or **Make share-ready clips**
for all approved clips. Each is an MP4 in the export folder's `vertical/` (1080×1920 for 9:16,
1080×1350, 1080×1080 or 1920×1080 for the others, whose file names end in `-4x5`, `-1x1` or
`-16x9`), with captions a few words at a time, the title at the top, an end card, and the
volume evened out. Each of those can be turned off on the Settings page, where the end
card's text is set too; uncheck **Captions** or **Title** on a clip's card, before or after
approving it, to leave it out of that clip. Once made, the section names the file, and says **Changed since
you made it** if anything that goes into it changes. Captions are the transcript's own
words: you can fix a misheard word, one for one. From the command line:
`uv run churchclips export "path/to/sermon.mp4" --vertical`, which sends nothing anywhere.

## Send to YouTube

You're in control: nothing is sent until you confirm it, one video at a time.

- **Connect once** in **Settings → YouTube**. You make a free Google project of your own, with
  the steps on the page, and sign in. YouTube wants a
  separate project for each app, so don't reuse Stream Scheduler's. The sign-in is kept in the Mac's Keychain or Windows Credential Manager.
- **Send a clip:** make it share-ready, then press **Send to YouTube** in the same section.
  Fill in the title, the description, who can see it and whether it is made for kids, press
  **Review**, check it, and press **Send it**.
- **Send the full sermon:** the **Full sermon** card on the sermon's page sends the video you
  added, unchanged, with a thumbnail of your own if you like. YouTube takes videos over 15
  minutes only from channels verified by phone.
- **Schedule:** choose **Schedule** and a date and time. YouTube releases it, so your computer
  can be off by then. Change or cancel a release in YouTube Studio.
- **While it sends,** keep the app open. A dropped connection picks up where it left off. If
  the app closes partway, check YouTube Studio before sending it again.
- **See how they did:** **YouTube results** lists the videos you sent with their views, likes,
  comments and first-7-day views. It asks YouTube only while you look, and keeps nothing on disk.
  First-week views need the YouTube Analytics API turned on in your Google project.
- **Disconnect** ends the app's access at Google and deletes the sign-in, links and results kept
  here. Your videos stay on YouTube. The app's **Privacy and terms** page says what it keeps.
- Connecting, sending and results work only on the computer that runs the app.

**Your church's look.** The Settings page's **Caption look** card sets the look every clip
starts from, and lists your saved looks, to rename or remove (clips that used a removed
look go back to your default). **Your own font** adds a TTF or OTF file, up to 10 MB, for
your looks; use only fonts your church has the right to use. The fonts that come with the
app are listed in `THIRD_PARTY_LICENSES.md`.

## Settings

The review app's **Settings** page (`churchclips serve`, then Settings) changes the
everyday options: the shortest, target and longest clip length, whether the
finder learns from your decisions, the share-ready clips' captions, title and
end card, and their look. It saves them in `churchclips.toml` in the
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
