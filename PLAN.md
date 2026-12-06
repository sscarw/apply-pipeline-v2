# Implementation Plan

Companion to [SPEC.md](SPEC.md): SPEC says _what_ the system is, this file says _in what
order it gets built_ and _how each piece is confirmed_ before the next one starts. Why a
decision was made: [docs/adr/](docs/adr/). Numbers: [docs/measurements.md](docs/measurements.md).

**Status:** ☐ not started · ◐ built, awaiting the owner's verification · ☑ verified by the owner

## How we work

Every change to application code belongs to a **block**: new functionality, a group of
fixes, or a change to existing behaviour. A change that touches no application code (docs,
CI, infrastructure, the way of working) needs no block and no version bump, but updates
SPEC, README and `docs/` wherever they become untrue.

1. **Plan.** The block is written here before any code: a row in the table and a section
   with **Goal** (what and why), **Scope** (numbered, concrete, with the decisions made and
   what is left out), **Acceptance criteria** (numbered; each one something a person can
   do and observe) and **Risk**. Open decisions are settled with the owner, not guessed.
   External behaviour nobody has confirmed (an API, a site, an SDK) is tried first and the
   findings go to `docs/`. Then stop: building starts when the owner says so.
2. **Build** that block and nothing else. A problem found on the way goes to
   [Known issues](#known-issues), not into the change. If the plan turns out wrong, say so
   and record the change and the reason in the block. In the same change:
   - SPEC.md, wherever the block makes it untrue;
   - the version: one minor bump per block, in `pyproject.toml` and `uv.lock`;
   - CHANGELOG.md: one entry per block;
   - docs/measurements.md: before/after numbers for any change to a prompt, a model, a
     filter or a source's behaviour.
3. **Test.** All quality gates (SPEC §10) pass. Every acceptance criterion that can be
   checked is checked by running the real thing, on a copy of the data, never the
   original. The block gets **Built** (date, version, what was done per scope item, any
   change from the plan), **Tested** (what was run and seen) and **Not tested**
   (everything not checked). A check that was not made is never claimed. Status ◐.
4. **Verify and commit.** The owner runs the acceptance criteria (locally until block 19
   puts up a dev server, then there), commits to `main` and pushes; CI must go green. Status ☑. The next block
   starts when the owner says so.

There are no feature branches: one developer, one `main`, protected by CI and by the
verification step. Decisions worth remembering get a short record in `docs/adr/`, worded
or approved by the owner.

| #   | Block                                                | Status | Depends on |
| --- | ---------------------------------------------------- | ------ | ---------- |
| 1   | Foundation                                           | ☑      | —          |
| 2   | Database and integration tests                       | ☑      | 1          |
| 3   | LLM judge v1                                         | ☑      | 1          |
| 4   | Multi-user domain: criteria, profiles, matches       | ☑      | 3          |
| 5   | Multi-user schema and repositories                   | ☑      | 2, 4       |
| 6   | Judge v2 against weighted criteria, decision log     | ☑      | 5          |
| 7   | Judging service and composition root                 | ☑      | 6          |
| 8   | Vacancy collection                                   | ☑      | 7          |
| 9   | Background jobs, budgets, structured logs            | ☐      | 8          |
| 10  | Design session, sign-in, first UI                    | ☐      | 9          |
| 11  | Questionnaire and criteria generation                | ☐      | 10         |
| 12  | CV upload and extraction                             | ☐      | 11         |
| 13  | Embeddings: duplicates across sources, similar jobs  | ☐      | 8          |
| 14  | E-mail digest                                        | ☐      | 9          |
| 15  | Two languages, EN and UK                             | ☐      | 10         |
| 16  | Evals: labelled set, tracing, calibration, models    | ☐      | 7          |
| 17  | MCP server                                           | ☐      | 10         |
| 18  | Data export and deletion, security, telemetry        | ☐      | 10         |
| 19  | Azure with Terraform, continuous deploy, release 1.0 | ☐      | 9–18       |
| 20  | Demo, landing page, legal pages                      | ☐      | 19         |
| 21  | README, architecture, interview prep                 | ☐      | 20         |

Blocks 1–8 were built before this way of working; their sections are a summary of the
history, not plans. The commits are the detailed record.

---

## Block 1 — Foundation

**Built** 2026-09-15 (`b903275`, `b16470c`): uv project on Python 3.13, ruff, strict mypy,
pre-commit, CI on GitHub Actions, pydantic-settings, docker-compose (PostgreSQL with
pgvector, Redis), the first vacancy model with a status state machine.

## Block 2 — Database and integration tests

**Built** 2026-09-17 – 09-21 (`385a75d`, `e7c7818`): SQLAlchemy models, the first Alembic
migration, integration tests on a real PostgreSQL through testcontainers.

## Block 3 — LLM judge v1

**Built** 2026-09-21 (`4e2c14e`): a LangGraph graph around a Pydantic AI agent with typed
output and a fallback model. Baseline on 30 labelled vacancies in docs/measurements.md.

## Block 4 — Multi-user domain

**Goal:** from a tool for one person to a service where anyone builds their own profile.
**Built** 2026-09-26 (`5046ac7`): Vacancy without a status (shared catalogue); User;
versioned CandidateProfile; criteria with priorities; Match with the status machine;
scoring in code (ADR 03, ADR 04).

## Block 5 — Multi-user schema and repositories

**Built** 2026-09-26 – 09-27 (`54836b3`, `783c434`): users, candidate_profiles, matches,
match_status_changes; repositories that never commit; mappers between rows and domain.

## Block 6 — Judge v2 and the decision log

**Built** 2026-09-27 (`27e39ec`, `ceb634a`, `b158ee9`): the judge answers met / not met /
unknown per criterion with a quote checked against the text; every call is logged with
tokens and cost; the same key is never paid for twice (ADR 05).

## Block 7 — Judging service and composition root

**Built** 2026-11-28 – 12-05 (`a4a3358`, `30e5a02`, `8062145`): unit of work; the
three-phase judging service; `bootstrap.py`; local seed and scripts; judge switched to
`gpt-6-luna` after a comparison of four models; rejected requests told apart from an
unavailable model (ADR 06).

## Block 8 — Vacancy collection

**Built** 2026-12-05 – 12-06 (`ac5b2e4` … `3c4f42a`):

1. Polite HTTP client and adapters for Djinni, DOU, Happy Monday, Remote OK and ДЦЗ;
   work.ua and robota.ua built but off (Cloudflare challenge, ADR 07).
2. Reading a vacancy from any link, with an SSRF guard.
3. Ingest: upsert by content hash, matches for every active user, changed vacancies
   marked.
4. Quick filters before the judge (ADR 08).
5. Archive after 30 days unseen, a log of source runs with an unhealthy streak, skipping
   pages read in the last 7 days, re-judging changed vacancies, adding a vacancy by link
   or by text (ADR 09).

**Tested:** 959 tests (unit + integration); live ingest of Djinni, DOU, Remote OK and
Happy Monday; Happy Monday's second run 148 s → 16 s; quick filters on stored data
(docs/measurements.md); adding by link and by text against the local database.
**Not tested:** ДЦЗ and Djinni in the final ingest code (run in their own commits);
archiving on real data (nothing is 30 days old yet).

---

## Block 9 — Background jobs, budgets, structured logs

**Goal:** collection and judging run on their own on a schedule; two runs never overlap or
pay twice; no user spends more than their monthly budget and the service never more than
its global cap; a new user gets their first feed without waiting for new vacancies; and any
run can be explained afterwards from its logs. Asked by the owner on 2026-12-06; Celery +
Redis (ADR 11).

**Scope:**

1. **Celery app** in `entrypoints/worker.py`: Redis as broker, no result backend (the
   database is the only source of truth for what happened, as in IEG), JSON serializer,
   `task_acks_late`, `task_reject_on_worker_lost`, prefetch 1, soft and hard time limits
   per task, Redis `visibility_timeout` longer than the longest hard limit (otherwise
   Redis hands a running task to a second worker), timezone Europe/Kyiv.
2. **Async inside tasks:** one event loop and one `Container` (engine, HTTP client) per
   worker process, created on `worker_process_init` and closed on shutdown; a task runs
   its service on that loop. Locally on Windows the worker runs with `--pool=solo`
   (Celery's prefork pool does not run on Windows); in Docker it is prefork.
3. **Tasks:**
   - `ingest_source(source)` — one source; when it created or changed matches, it
     enqueues `judge_due_users` (the ingest transaction is already committed by then);
   - `judge_due_users()` — enqueues `judge_user` for every active user with a profile and
     something due;
   - `judge_user(user_id)` — one batch of `JUDGE_BATCH_SIZE` model calls; if more is due
     and the run did not stop early, it enqueues itself again, so a long backlog never
     becomes one long task;
   - `backfill_user(user_id)` — gives a user `new` matches for the non-archived vacancies
     seen in the last `BACKFILL_DAYS` (7), then enqueues `judge_user`. Started for now by
     `scripts/enqueue.py backfill --email ...`; block 11 starts it when the questionnaire
     is done.
4. **Schedule (beat):** every enabled source once a day, staggered from 07:00 Kyiv time;
   ДЦЗ at 09:00 (the file appears on working days); `judge_due_users` every hour as a
   safety net. Times are settings.
5. **No overlap:** a Redis lock per source and per user (`SET NX` with a token and a TTL
   longer than the task's hard limit, released only by its owner). A task that finds the
   lock taken logs it and exits.
6. **Budgets:** before every model call the service checks the user's spend this month
   (Kyiv calendar month, `judge_decisions.cost_usd`) plus the expected cost of one call
   (the mean of the last 50 paid calls, $0.001 when there are none) against
   `monthly_budget_usd`. Over it, the run stops with `budget_exhausted` in its report and
   the matches stay `new`. A global monthly cap (`GLOBAL_MONTHLY_BUDGET_USD`) does the same
   for the whole service: quick filters still run, the model is not called.
7. **The batch counts model calls only** (Known issues 1 and 3): `limit` is spent on calls
   to the model; matches dropped by quick filters and matches already attempted under the
   current key no longer take places. The repository gets a query for "due" matches that
   excludes those with an attempt under the current profile, prompt and vacancy text.
8. **Structured logs:** one JSON object per line on stdout (stdlib `logging` with a JSON
   formatter, configured once for scripts and the worker). A `run_id` and the task name
   come from context variables and are on every line of a run. One `llm_usage` line per
   model call: model, input / output / cache-read tokens, cost, latency, outcome, prompt
   version, match id (no e-mail, no vacancy text). `run_id` is also stored on
   `source_runs` and `judge_decisions` (migration), so a run in the database can be
   matched to its log lines.
9. **A deadline per model call** (`JUDGE_CALL_TIMEOUT_SECONDS`, 60), below the task's soft
   limit, so a hung provider ends as `unavailable` instead of holding a worker.
10. **docker-compose:** `worker` and `beat` services from the Dockerfile image, after the
    database and Redis are healthy; `scripts/enqueue.py` to start any task by hand.

**Left out:** e-mail (block 14), progress shown in the UI (block 10), a task dashboard
(Flower), a result backend.

**Acceptance criteria:**

1. `docker compose up` starts the database, Redis, worker and beat; the worker's log is
   JSON lines.
2. `scripts/enqueue.py ingest dou`: a `source_runs` row appears; `judge_due_users` and then
   `judge_user` for the owner run by themselves; the matches are judged; every log line of
   that ingest carries the same `run_id`, which is also on its `source_runs` row; there is
   one `llm_usage` line per model call, and their costs add up to the run's decisions.
3. The same ingest enqueued twice at once: the second logs that the source is busy and
   does nothing.
4. `judge_user` for the owner enqueued twice at once: one judges, the other exits; no
   match gets two paid decisions.
5. The owner's monthly budget set below what they spent this month: no model call, the
   run reports `budget_exhausted`, the matches stay `new`. The same with the global cap,
   and quick filters still drop what they drop.
6. The worker killed with `docker kill` in the middle of judging: after a restart the task
   runs again and finishes; no decision is paid twice.
7. A short test schedule (settings overridden in `.env`): beat starts an ingest by itself.
8. A new user created with the owner's profile and backfilled: they get matches for the
   last 7 days' vacancies and those get judged.
9. Five matches whose last attempt was `invalid_output` and a batch of 5: fresh matches
   are still judged.
10. All quality gates pass; unit tests for the budget rule, the batch counting, the locks
    (with a fake) and task wiring; integration tests for the "due" query, the spend query
    and the new columns.

**Risk:** medium-high.
- Celery with async code is easy to get subtly wrong (a loop or a pool shared across
  processes).
- `acks_late` with Redis redelivers a task after `visibility_timeout`; set too short, a
  long ingest runs twice. The decision log keeps that from costing money; the locks keep
  it from doing the work twice.
- The prefork pool cannot be tested on Windows, only in Docker.

## Block 10 — Design session, sign-in, first UI

**Goal:** a person can sign in and work with their feed in a browser.

**Scope (draft):**

1. The design session from docs/DESIGN.md first: every screen, the client's journey,
   navigation, plans and limits without payment.
2. FastAPI, API-first: the JSON API under `/api`, and the built frontend served from the
   same origin (ADR 12).
3. `frontend/`: React 19 + TypeScript (strict) + Vite, ESLint, Vitest; a typed API client
   generated from FastAPI's OpenAPI schema; `tokens.css` moves there.
4. Sign-in: short access token, rotating refresh, sign out everywhere, CSRF, rate limits on
   sign-in.
5. The owner's settings (models, limits, budgets, schedule) in a database table, changed
   from an admin page without a deploy; a run reads them once when it starts (as in IEG).
6. A CLI for the admin (invites, spend); the feed with statuses; the form to add a
   vacancy by link or text; tests that one user can never see another's data (IDOR).
7. CI: type-check, lint and test the frontend next to the backend.

## Block 11 — Questionnaire and criteria generation

Questionnaire API and UI; criteria generated from the answers, edited by the user; ДЦЗ
keywords per user instead of one global list; filtered-out matches re-checked when the
profile changes.

## Block 12 — CV upload and extraction

Safe upload (size, type, parsing in a task), the model proposes profile fields, the user
confirms; CV deleted automatically after 6 months.

## Block 13 — Embeddings

pgvector: the same vacancy from two sources becomes one; "similar vacancies".

## Block 14 — E-mail digest

Morning digest of new good matches; own domain with SPF/DKIM; source alerts to the admin.

## Block 15 — Two languages

EN and UK in the UI, e-mails and the judge's summary; CI fails on an untranslated string.

## Block 16 — Evals

**Goal:** any change to the prompt, the model or the filters is measured before it lands.

**Scope (draft):** the labelled set moves into the repository; `evals/` runs the judge on
it and writes a report (apply recall, precision, agreement, cost, tokens, cache share,
invalid answers) with `--limit`, `--repeat`, `--max-cost`; reports are not committed;
evals cost money and are not part of the test suite or CI; a paid smoke check of the
fallback chain; Langfuse through OpenTelemetry; calibration against the owner's labels; a
prompt-injection set; a comparison of 4–6 models (recall ≥ 90 % at the lowest cost wins);
Jev as a judge candidate; the results recorded in docs/measurements.md.

## Block 17 — MCP server

The feed and the judge available to an MCP client.

## Block 18 — Data export and deletion, security, telemetry

Export my data as JSON, delete my account with everything in it, security headers,
pip-audit and Dependabot, OpenTelemetry to Application Insights.

## Block 19 — Azure with Terraform, continuous deploy, release 1.0

**Goal:** the service runs on Azure, every push to `main` that passes CI is deployed, and a
bad release rolls itself back.

**Scope (draft):**

1. Terraform for every Azure resource (compute, PostgreSQL, Redis, storage, DNS), dev and
   production from the same code; state in Azure Storage, never in git; secrets out of
   the state where possible.
2. CI builds the image, starts it the way the server will (smoke test), pushes it to GHCR,
   deploys to dev on `main` and to production on a tag.
3. Deploy: migrations, waits for running jobs, database snapshot first, automatic
   rollback if the new release is not healthy.
4. Backups with a tested restore; a database user with the least rights; a health check;
   `docs/operations.md` (how to deploy, roll back, restore).
5. Release 1.0.

**Risk:** medium; the compute choice (VM vs Container Apps) is settled in a short spike.

## Block 20 — Demo, landing page, legal pages

Read-only demo with no model calls, landing page, privacy policy and terms.

## Block 21 — README, architecture, interview prep

---

## Known issues

Found on the way and not fixed yet; each names the block expected to take it.

| # | Issue | Block |
|---|---|---|
| 1 | `invalid_output` matches stay `new` and keep taking places in `limit`; enough of them starve fresh matches | 9 |
| 2 | Two judging runs for one user at the same time are only made safe by the decision log; no lock yet | 9 |
| 3 | Quick-filtered matches also take places in `limit` | 9 |
| 4 | `filtered_out` matches are not re-checked when the profile changes | 11 |
| 5 | ДЦЗ titles are filtered by one global keyword list | 11 |
| 6 | The SSRF guard does not stop DNS rebinding (httpx resolves again when connecting) | 19 |
| 7 | For any other site, the id from a pasted link (`identify`) and from reading it (final URL after redirects) can differ | 11 |
| 8 | A vacancy a user added by hand still goes through the quick filters | 11 |
| 9 | A page skipped as fresh is re-read only after 7 days, so a change shows up late | — |
| 10 | Prompt cache across vacancies is not measured on `gpt-6-luna` in production-like runs (`openai_prompt_cache_key` unused) | 16 |
| 11 | work.ua and robota.ua answer with a Cloudflare challenge; they stay off (ADR 07) | — |
| 12 | The labelled set lives outside this repository, so `seed_local.py` fails on a fresh clone | 16 |
