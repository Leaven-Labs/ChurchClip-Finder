# M0 spike findings

Date: 2026-12-13. This is throwaway code in this folder. Its outputs (audio, transcripts, LLM responses, watch pages) are written to the git-ignored `out/` folder and are not part of the repository.

## Setup

- **Machine:** Apple M2 Max (8 performance + 4 efficiency cores), 32 GB, macOS 27.2.
- **Libraries:** faster-whisper 1.2.1 (CTranslate2 4.9.3) and mlx-whisper 0.4.3 (MLX 0.32.5).
- **Test material:** two edited sermon videos, 1080p H.264 with AAC audio, referred to below as A (19.8 min) and B (21.5 min).
- **Transcription settings:** English, word timestamps, and the same vocabulary prompt for every run.
  - faster-whisper: beam size 5. CPU runs use int8 with 8 threads; MPS runs use float16.
  - mlx-whisper: float16 with greedy decoding (mlx-whisper has no beam search).
- **LLM:** `qwen/qwen4-35b-a3b` (Q4_K_M, a reasoning model), served by LM Studio on a separate machine on the local network. One call per sermon, with `prompt_draft.md`, temperature 0.3 and JSON-schema output.

## 1. Transcription speed

The table shows transcription time only. Model load took 0.3–2.3 s in every run, and the models were downloaded before timing.

| Engine | Model | A | B | Real-time factor | Peak memory |
|---|---|---|---|---|---|
| mlx-whisper (GPU) | large-v3-turbo | 51 s | 46 s | 0.035–0.043 | 2.9 GB |
| mlx-whisper (GPU) | large-v3 | 104 s | 107 s | 0.083–0.088 | 4.3 GB |
| faster-whisper, MPS (GPU, experimental) | large-v3-turbo | 118 s | 144 s | 0.099–0.112 | 3.7 GB RSS |
| faster-whisper, MPS (GPU, experimental) | large-v3 | 255 s | 337 s | 0.215–0.261 | 5.0 GB RSS |
| faster-whisper, CPU int8 | large-v3-turbo | 196 s | 225 s | 0.166–0.175 | 3.4 GB RSS |
| faster-whisper, CPU int8 | large-v3 | 761 s | 901 s | 0.642–0.699 | 6.1 GB RSS |

- The slowest configuration took 15 min for a 21.5-min sermon.
- CTranslate2 4.9 has an experimental Apple Metal (MPS) backend. On it, faster-whisper ran 1.6× faster than on the CPU with large-v3-turbo and 3× faster with large-v3. This contradicts ROADMAP 4.1, which says faster-whisper cannot use the Mac's GPU.

## 2. Transcript agreement and word timings

`compare.py` aligns the word sequences of each pair of runs with difflib, then compares the timings of the words that match.

- **Same model, different engine:** 96–99.8% of words match. Matched word times differ by 0.00 s at the median and 0.02–0.04 s at p90.
- **large-v3-turbo vs large-v3:** matched word times differ by 0.08–0.10 s at the median and 0.16–0.20 s at p90.
- **Which timings are more accurate:** not determined. An energy-onset check against the audio gave results that depended on the detector's settings and moved all runs equally, so it was discarded.

**Dropped or inserted passages.** Each run was compared with faster-whisper CPU large-v3. The table counts places where 6 or more consecutive words differ:

| Run | A | B | Notes |
|---|---|---|---|
| faster CPU turbo | 3 | 1 | The same short differences appear in every turbo run, so the reference may be the one in error there |
| faster MPS turbo | 4 | 1 | One inserted loop: a single word repeated 12 times over closing music |
| mlx turbo | 7 | 1 | One 13-word sentence dropped; one passage of about 20 s where a phrase repeats and about 49 words are lost |
| faster MPS large-v3 | 9 | 4 | Inserted passages of 6–35 words |
| mlx large-v3 | 7 | 7 | Inserted passages of 7–22 words |

- **Where errors occurred:** every repetition loop occurred over music or low-level audio.
- **Most consistent:** faster-whisper large-v3-turbo with beam search, on both test videos.

### Result: Mac default

**faster-whisper, large-v3-turbo, CPU int8, beam size 5.** It takes about 3.5 min per sermon on this machine and produced the fewest disagreements.

- **MPS:** 40% faster than the CPU, but the backend is marked experimental and produced one repetition loop.
- **mlx-whisper:** 4× faster than the CPU default, but greedy decoding produced the largest dropped passage.

## 3. Finder: one LLM call per sermon

- **First attempt:** `max_tokens` was 12,000, and the model used all of it on reasoning for both sermons and returned empty content. The reasoning text showed it adding up sentence durations by hand to check clip lengths. That was four calls of about 260 s each.
- **Change:** each numbered sentence line now gives its start time as well as its duration, the prompt asks for lengths to be computed by subtraction, and `max_tokens` is 32,000. The code still uses only the sentence indices the model returns.

| | A | B |
|---|---|---|
| Sentences | 201 | 268 |
| Prompt / completion tokens (reasoning) | 8,075 / 15,928 (14,570) | 10,568 / 18,274 (16,855) |
| Latency | 361 s | 427 s |
| Valid JSON | first attempt | first attempt |
| Candidates | 16 | 15 |
| Length 20–45 s, valid indices, no overlaps | 16 / 16 | 15 / 15 |
| Flagged by code: opening connective or pronoun | 1 | 6 |

- **Openings:** the prompt says not to start a clip with a word that points back to earlier material, yet 7 of 31 candidates did. The code flagged all 7.
- **Reasoning share:** about 90% of completion tokens.
- **Order:** candidates were not returned in time order.
- **Transcript used:** these candidates were built from the mlx-whisper large-v3-turbo transcript, which was chosen before the comparison in section 2.

## 4. Review of the candidates

One reviewer watched all 31 candidates and marked each one usable or not usable as a short that leads viewers to the full sermon.

| | A | B |
|---|---|---|
| Marked usable | 13 of 16 | 9 of 15 |

Problems found in review, by cause:

| Problem | Count | Measured cause |
|---|---|---|
| End cut includes the first sound of the next sentence | 3 | The pause after the last word was 0.10–0.18 s. The ROADMAP 4.7 rule cuts at the middle of that pause, 0.05–0.09 s before the next word's transcribed start. |
| Story ends before its punchline | 1 | The model ended the range one sentence before the punchline |
| Thought incomplete at the end | 1 | The sentence that completes it was misrecognized in the mlx transcript, so the model could not see it |
| Too little room after a punchline | 1 | The cut came 0.6 s after the last word, inside a 1.5 s pause. The audio in that pause measured −37 to −50 dB, with no clear laughter. |

## 5. Implications for later milestones

- **M1:**
  - Transcription default: faster-whisper large-v3-turbo, CPU int8, beam size 5. Offer `device = "mps"` as an option.
  - Add a voice-activity filter or trim non-speech audio. All the repetition loops occurred over music or low-level audio.
  - faster-whisper's own audio decoder fails with the current PyAV release (`metadata_errors`). Pass it samples from the ffmpeg-extracted WAV instead.
  - After sentence splitting (4.2), the longest sentence was 16.9 s. Sentences as short as 0.1 s occur.
- **M3, cut points:** when the pause after the last word is short (under about 0.25 s), the midpoint rule is not enough. Snap the cut to the quietest point in the audio between the last word and the next one, and consider a short fade.
- **M3, model input:** give sentence start times in the numbered transcript. A reasoning model given durations alone spent its whole output budget adding them up.
- **M3, local reasoning models:** budget at least 32k output tokens, or test with reasoning turned off, and record reasoning tokens separately.
- **M3, validators and ordering:** the model does not reliably follow the opening rule, so the validators and the cold read are needed. Order candidates in code; the model's order is not chronological.
- **M3, stories and jokes:** a story or joke should not end before its punchline. Add this to the candidate prompt and test it on the golden set.
- **ROADMAP:** update 4.1 (faster-whisper can use the Mac GPU through MPS) and the open question on the Mac default.
