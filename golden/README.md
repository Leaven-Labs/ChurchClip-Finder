# Golden set

The clips a person would have picked by hand from 3–5 past sermons: the yardstick for
every change to the finder (ROADMAP section 5). One `<sermon>.yaml` per sermon, with
times and notes only. Videos, transcripts and names are never committed: a file points
at its video by the video's hash.

```yaml
sermon: "2026-11-29"          # neutral id; also the file name, golden/2026-11-29.yaml
video_sha256: 092b604a6119    # first 12+ characters of the video's hash
clips:
  - start: "00:12:04.5"       # HH:MM:SS.s, MM:SS.s or seconds
    end: "00:12:36.0"
    note: "Short story with a clear turn; ends on a line that sums up the point"
```

## Marking a sermon

```
uv run churchclips transcribe "path/to/sermon.mp4"     # prints the hash
uv run churchclips golden new "path/to/sermon.mp4" --id 2026-11-29
uv run churchclips sentences 092b604a6119              # timecoded sentences
```

Pick the clips you would post, without looking at what the finder proposes. Aim for
20–45 seconds each (eval warns otherwise), and say in the note why each one works.

## Scoring

```
uv run churchclips eval golden/
```

A golden clip is found when one of the 8 shown candidates covers at least half of it.
The report (under `data/reports/`, never committed, as it quotes the sermon) lists
found@8 per sermon and overall, the misses and the surprises. Every run is recorded in
the database. Sermons that are not transcribed yet, or have no clips marked, are
skipped and listed.
