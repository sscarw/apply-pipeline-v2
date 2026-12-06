# Measurements

Numbers measured on real data, newest last within each section. An estimate is labelled as
one. A change to a prompt, a model, a filter or a source's behaviour adds its before/after
here (PLAN.md, "How we work").

## Judge quality and cost

The labelled set: 30 Djinni and DOU vacancies the owner marked `apply` or `skip` by hand
(7 or 8 of them `apply`, depending on the set version), judged against the owner's own
profile (`scripts/my_profile.py`) with `scripts/judge_sample.py`.

- **Agreement:** how many of the 30 got the same apply/skip as the owner's label.
- **Apply recall:** how many of the `apply` vacancies the judge kept. Losing one is the
  worst error, so this matters more than agreement.

| Date | Judge | Model | Agreement | Apply recall | Cost (30) | Notes |
|---|---|---|---|---|---|---|
| 2026-09-21 | v1 (stop factors) | gpt-4.1-mini | 19/30 | 8/8 | — | all 11 misses were an extra `apply` |
| 2026-09-27 | v2, first run | gpt-4.1-mini | 11/30 | 5/7 | $0.0845 | old schema fields still in the prompt; 139k input tokens (repeats) |
| 2026-09-27 | v2 | gpt-4.1-mini | 14/30 | 6/7 | $0.0508 | 69k input (~2.3k per vacancy), 0 invalid, 0 cache reads |
| 2026-11 | v2 | gpt-4.1-mini | 14/30 | 5/7 | $0.051 | model comparison, same day for all four |
| 2026-11 | v2 | gpt-6-luna, effort `none` | 12/30 | **7/7** | **$0.010** | 64 % of input from cache; **chosen** (ADR 06) |
| 2026-11 | v2 | gpt-6-luna, Responses API, effort `low` | 13/30 | 7/7 | $0.0098 | candidate for block 16 |
| 2026-11 | v2 | gpt-5.6-luna | 9/30 | 6/7 | $0.022 | fallback |

- Per vacancy on `gpt-6-luna`: **≈ $0.0004** (estimate for 300 vacancies a month: ≈ $0.12
  per user before quick filters).
- Discarded answers (a quote not found in the text, or an unknown criterion): 33 of ~400
  on the first v2 run, ≈ 8 %; quotes were kept since it stayed under 10 %.
- Why v2 agrees less often than v1 has not been analysed; block 16 measures agreement
  against a score threshold and looks at the disagreements one by one.

### Prompt cache key (block 9)

The labelled set judged with `openai_prompt_cache_key` (a hash of user, profile version and
prompt version) on `gpt-6-luna`, 2026-12-06, against the same run without it:

| Run | Cache reads / input tokens | Cost (30) | Agreement | Apply recall |
|---|---|---|---|---|
| without the key (2026-11, the comparison run above) | ≈ 64 % | $0.010 | 12/30 | 7/7 |
| with the key | 63.8 % (45 791 / 71 797) | $0.009911 | 13/30 | 6/7 |

No measurable gain: with one user every call already shares the same prefix and lands on
the same cache. The key stays (it costs nothing) and is measured again with many users in
block 16. The lost `apply` is the run-to-run spread of the model, not the key (the request
is the same apart from the key); block 16 measures that spread.

OpenAI dashboard for the same day (all calls, 2026-12-06): 250 500 input tokens, of them
162 435 cache reads (64.8 %), 75 717 cache writes and 12 348 uncached; 45 043 output tokens;
peak use 0.2 % of the token limit per minute. Cache writes are not stored by us (PLAN.md,
known issue 13).

### Fallback chain check

`scripts/check_fallbacks.py`, 2026-12-06: `gpt-6-luna` ok in 0.8 s for $0.000004,
`gpt-5.6-luna` ok, `claude-haiku-5-5` no key; with a wrong OpenAI key both models
`rejected` (HTTP 401) and the script exits with 1.

## Background jobs

On a copy of the local database, 2026-12-06 (PLAN.md, block 9):

| What | Result |
|---|---|
| Ingest of DOU, then judging by itself in batches of 5 | 12 batches, 55 model calls, ≈ $0.021 |
| Backfill of a new user with the owner's profile (7 days) | 194 matches created (196 in the end, see PLAN.md); 129 quick-filtered; 67 calls in 14 batches, $0.0248 |
| Worker killed after 2 calls | the task ran again after the visibility timeout and judged only the rest; 0 paid twice |

## Quick filters

Dry run of `quick_filter` over the stored vacancies against the owner's profile,
2026-12-05: vacancies left for the paid judge.

| Source | Stored | Left after filters |
|---|---|---|
| Remote OK | 99 | 13 |
| DOU | 23 | 20 |
| Djinni | 25 | 25 |

## Collection

| Date | What | Result |
|---|---|---|
| 2026-12-05 | First ingest, Remote OK + DOU | 117 new matches; a second run: all unchanged |
| 2026-12-06 | Happy Monday, 4 categories, first run | 30 new, 148 s (one request per vacancy, 4 s apart) |
| 2026-12-06 | Happy Monday, second run, pages read in the last 7 days skipped | 30 seen without details, **16 s** |
| 2026-12-05 | ДЦЗ daily file | ~117 MB, ~33 000 vacancies of every profession |
