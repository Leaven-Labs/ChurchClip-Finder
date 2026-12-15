# Golden set

The clips a person would have picked by hand from 3–5 past sermons: the yardstick
for every change to the finder (ROADMAP section 5).

**The golden set is kept on each computer, not in this repository.** Notes about
why a clip works are opinions about a real sermon, and the repository will be
public. By default the files live in the data folder: `~/Movies/ChurchClips/golden/`
on a Mac, `~/Videos/ChurchClips/golden/` on Windows (`paths.golden_dir` to change).
This folder in the repository only documents the format.

## Marking clips

```
uv run churchclips serve        # then open "Golden set" at http://127.0.0.1:8000
```

Pick a sermon, play it, press **Start here** where a clip should begin and **End
here** where it should end, add a note on why you'd post it, and **Save clip**.
The page shows what's being said at the playhead, and **Preview** plays your range.
It deliberately doesn't show the finder's suggestions, so your picks stay your own.
Aim for 20–45 seconds per clip.

## The file format

One `<sermon>.yaml` per sermon (the page writes these; hand edits are fine):

```yaml
sermon: "advent-1"            # local id; also the file name
video_sha256: 092b604a6119    # first 12+ characters of the video's hash
clips:
  - start: "00:12:04.5"       # HH:MM:SS.s, MM:SS.s or seconds
    end: "00:12:36.0"
    note: "Short story with a clear turn; ends on a line that sums up the point"
```

## Scoring

```
uv run churchclips eval                                  # the baseline
uv run churchclips eval --finder llm                     # the finder
uv run churchclips eval --finder llm --compare candidates=v2
```

A golden clip is found when one of the 8 shown candidates covers at least half of
it. Reports (under the data folder's `reports/`) list found@8 per sermon and
overall, the misses and the surprises.
