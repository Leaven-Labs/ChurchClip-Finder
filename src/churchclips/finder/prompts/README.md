# Prompts

Versioned prompt files live here as `name_vN.md` (for example `map_v1.md`).
Never edit a released version in place: add `vN+1` and point
`finder.prompt_versions` at it. Every run records the prompt versions it used.

| Name | Used for |
|---|---|
| `system` | System prompt shared by the sermon map and candidates passes (shared so the transcript is cached between them) |
| `map` | Pass 1: the sermon map (ROADMAP 4.3) |
| `candidates` | Pass 2: candidate clips (4.4). Placeholders: `{count}`, `{min_seconds}`, `{max_seconds}`, `{target_seconds}`. v2 adds `{examples}`: up to 5 approved and 5 rejected past clips from other sermons (M5) |
| `coldread` | Pass 3: the cold read, which sees only one clip's text (4.6) |
| `consistency` | Pass 3: the gist compared with the sermon map (4.6) |
