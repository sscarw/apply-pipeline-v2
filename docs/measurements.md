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
