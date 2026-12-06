# Changelog

Notable changes, one entry per block of [PLAN.md](PLAN.md). The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the minor version goes up by one
per block, so 0.N.0 is the state after block N.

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
