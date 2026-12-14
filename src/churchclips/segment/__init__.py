"""Segmentation: words to sentences, pauses and timecodes."""

from churchclips.segment.sentences import (
    Sentence,
    format_timecode,
    parse_timecode,
    split_sentences,
)

__all__ = ["Sentence", "format_timecode", "parse_timecode", "split_sentences"]
