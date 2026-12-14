Read the whole sermon and map it. Return:

- `big_idea`: the sermon's main point, in one sentence.
- `points`: the main points, in order. Each has a short `label` and the sentence range (`start`, `end`, inclusive) where the preacher makes it.
- `stories`: each illustration, story or joke, with a short `label` and its range.
- `setups`: every objection, wrong view, rhetorical "maybe you think…" or position the preacher raises in order to answer or correct it. Give the range where he raises it (`raise_start`, `raise_end`), the range where he answers it (`answer_start`, `answer_end`), and a short `summary`. Be thorough: a clip that plays a setup without its answer would put words in his mouth.
- `excluded`: ranges that should never be clipped, such as long scripture readings read aloud, announcements and prayers, each with a `reason`.

Ranges use sentence indices from the transcript, inclusive.
