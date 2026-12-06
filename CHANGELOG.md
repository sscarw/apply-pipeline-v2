# Changelog

Notable changes, one entry per block of [PLAN.md](PLAN.md). The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the minor version goes up by one
per block, so 0.N.0 is the state after block N.

## [0.9.0] - 2026-12-06

- **Background jobs:** a Celery worker and beat (Redis as the broker) collect every
  source once a day, staggered from 07:00 Kyiv time (ДЦЗ at 09:00 on working days), and
  judge what is new right after.
  A long backlog is judged as a chain of short batches; a task lost with its worker runs
  again. `scripts/enqueue.py` starts any task by hand.
- **No overlap:** a Redis lock per source and per user; a second run finds it and does
  nothing.
- **Budgets:** each user's monthly budget and a global monthly cap are checked before
  every model call; over either, judging stops and the matches wait.
- **A batch counts model calls only:** quick-filtered matches and ones already paid for
  no longer take places in it.
- **A new user's first feed:** backfill gives them matches for the last 7 days'
  vacancies and judges them.
- **Structured logs:** JSON lines with a run id, which is also stored with each source
  run and judge decision; one `llm_usage` line per judge call.
- **A deadline per model call**, a prompt cache key per user and profile version, and
  `scripts/check_fallbacks.py` to check every model of the fallback chain.
- **Migrations** up to `e3a91c0d5b27`.

## [0.8.0] - 2026-12-06

The first recorded version: everything built in blocks 1–8.

- **Vacancy collection** from Djinni, DOU, Happy Monday, Remote OK and the State Employment
  Service's open data (ДЦЗ), politely: an honest User-Agent, 4 s between requests to a
  site, a stop on any refusal. work.ua and robota.ua are built but off: both answer with a
  Cloudflare challenge.
- **One catalogue for everyone:** a vacancy is stored once; a changed text is noticed by
  its content hash; a vacancy unseen for 30 days is archived, but only after a run of its
  source went cleanly. Every run of every source is logged, and a source failing several
  runs in a row is flagged.
- **A vacancy by hand:** by its link (any site with schema.org JobPosting, with an SSRF
  guard), or by pasting its text when a site refuses us.
- **Judging per user:** quick filters in code (region, office city, salary, seniority)
  drop the clearly unsuitable for free; the model answers each of the user's criteria with
  a quote checked against the text; the score is computed in code. `gpt-6-luna`, about
  $0.0004 a vacancy, with fallbacks on outages only.
- **Re-judging:** when a vacancy changes, its scores are judged again; a status the user
  chose is kept.
- **Every model call is logged** with tokens and cost and never paid for twice.
- **Migrations** up to `b41c8e2f9a07`.
