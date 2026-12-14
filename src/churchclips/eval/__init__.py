"""Evaluation: golden set, matcher, baseline and reports (ROADMAP 5)."""

from churchclips.eval.baseline import BaselineFinder
from churchclips.eval.golden import GoldenClip, GoldenError, GoldenSermon, load_golden_dir
from churchclips.eval.matching import coverage, score_sermon

__all__ = [
    "BaselineFinder",
    "GoldenClip",
    "GoldenError",
    "GoldenSermon",
    "coverage",
    "load_golden_dir",
    "score_sermon",
]
