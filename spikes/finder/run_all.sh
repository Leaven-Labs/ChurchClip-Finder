#!/bin/sh
# M0 spike: run every engine x model x sermon, one at a time so timings don't compete.
# Usage: sh spikes/finder/run_all.sh VIDEO [VIDEO...]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
for video in "$@"; do
  for engine in mlx faster; do
    for model in large-v3-turbo large-v3; do
      echo "== $(date +%H:%M:%S) $engine $model $(basename "$video")"
      uv run --script "$here/transcribe.py" "$video" --engine "$engine" --model "$model"
    done
  done
done
echo "== $(date +%H:%M:%S) done"
