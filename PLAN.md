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
3. **Test.** All quality gates (SPEC §11) pass. Every acceptance criterion that can be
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
| 9   | Background jobs, budgets, structured logs            | ◐      | 8          |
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
11. **Prompt cache across vacancies** (Known issue 10): the part of the request that is the
    same for every vacancy of one user (instructions, the user's criteria) comes first and
    the vacancy text last; `openai_prompt_cache_key` is set per user and profile version,
    so one user's calls land on the same cache. Before/after (cache share of input tokens,
    cost per vacancy) on the same vacancies go to docs/measurements.md.
12. **Fallback chain check:** `scripts/check_fallbacks.py` sends one tiny request to every
    model of the chain on its own and prints each as `ok`, `rejected` (4xx), `unavailable`
    or `no key`, with latency and cost; it exits non-zero when a model with a key fails.
    It costs money (≈ $0.001), so it is run by hand after a change of models or keys, never
    in CI.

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
11. Judging the same vacancies twice for the owner: the second run's `llm_usage` lines show
    cache-read tokens; the share and the cost per vacancy before and after are in
    docs/measurements.md.
12. `scripts/check_fallbacks.py` prints one line per model of the chain; with a wrong
    OpenAI key it shows `rejected` and exits non-zero; without an Anthropic key the last
    model shows `no key` and does not fail the run.

**Risk:** medium-high.
- Celery with async code is easy to get subtly wrong (a loop or a pool shared across
  processes).
- `acks_late` with Redis redelivers a task after `visibility_timeout`; set too short, a
  long ingest runs twice. The decision log keeps that from costing money; the locks keep
  it from doing the work twice.
- The prefork pool cannot be tested on Windows, only in Docker.

**Built** 2026-12-06, version 0.9.0:

1. Celery app in `entrypoints/celery_app.py` (testable, takes `Settings`); `worker.py`
   only builds it from the environment, sets up logging and makes it the current app.
2. One event loop and one `Container` per worker process, created at the first task
   (keyed by process id) and closed on `worker_process_shutdown` / `worker_shutdown`.
3. Tasks in `entrypoints/jobs.py`, with the follow-up tasks enqueued after the lock is
   released; `services/backfill.py`; `scripts/enqueue.py`.
4. Beat schedule from settings: staggered sources, ДЦЗ on working days, hourly
   `judge_due_users`.
5. `adapters/redis/locks.py`: `SET NX EX` with a token, released by a compare-and-delete
   script.
6. `domain/budget.py`; per-user and global monthly budgets checked before every call;
   `budget_exhausted` in the report.
7. `MatchRepository.list_due` replaces `list_stale`: leaves out matches with a paid
   attempt under the current key; the service pages through it until `limit` matches need
   the model. Known issues 1 and 3 are fixed.
8. `logs.py` and `run_context.py`; `run_id` on `source_runs` and `judge_decisions`
   (migration `e3a91c0d5b27`); `llm_usage` lines.
9. A deadline per model call; settings that would make jobs unsafe are refused at start.
10. `worker` and `beat` services in `docker-compose.yml`, both with `--quiet` so every line
    is JSON; `PYDANTIC_AI_NO_BANNER=1` in the image.
11. `openai_prompt_cache_key` per user, profile version and prompt version (a hash).
12. `adapters/llm/health.py` and `scripts/check_fallbacks.py`; a provider error shows only
    its HTTP status or error type, since a provider's message can quote part of the key.

Changes from the plan:
- **One `llm_usage` line per judge call**, not per model request: a retry after invalid
  output is summed into the same line, as it is in the decision row. It names the user and
  the vacancy key instead of the match id.
- **The soft limit is an `asyncio` deadline** inside the task, not Celery's
  `soft_time_limit`: Celery raises it in the worker thread, outside the event loop, where
  it cannot stop a coroutine cleanly.
- **The container is created at the first task**, not on `worker_process_init`, so the solo
  pool and prefork share one code path.
- **The global cap is approximate under concurrency:** each run reads the month's spend
  when it starts and adds only its own calls, so two runs at once can go over by about
  one batch.
- **Beat needed the app to be current.** Beat keeps its schedule in a shelve file; a
  crontab read back from it lost its app and counted in UTC, so a 15:28 entry would have
  fired at 17:28 Kyiv. `activate()` in `worker.py` fixes it; a unit test runs the
  persistent scheduler through a write and read-back.
- Tasks are registered with `shared=False`, so a second app made in the same process (as
  in tests) does not inherit the first one's tasks.
- `tests/unit/__init__.py` was added so unit test packages can import their shared fakes.
- Found in the review before the commit and fixed:
  - a paid call whose price is unknown was charged at the expected cost only inside its
    run; the month's spend summed it as 0, so later runs did not see it. The spend queries
    now count it as $0.001;
  - backfill gave a new user every recent vacancy, including ones another user added by
    hand (with their pasted text); it now takes only the enabled collected sources.

**Tested** (2026-12-06, on `apply_check`, a copy of the local database made with
`CREATE DATABASE … TEMPLATE`, dropped afterwards; worker and beat in Docker, prefork):
- AC1: worker and beat logs are JSON lines only (after `--quiet`).
- AC2: `enqueue.py ingest dou` → `judge_due_users` → `judge_user` in batches of 5, which
  re-enqueued itself 11 times; 55 `llm_usage` lines; per `run_id` their count and cost
  equal the run's decisions (the database rounds cost to 6 decimals); the `source_runs`
  row has the task id as `run_id`. The chain cost ≈ $0.021.
- AC3: two `dou` ingests at once: the second logged "source is busy with another run,
  skipped".
- AC4: two `judge_user` at once: one logged "user is being judged by another run,
  skipped"; no match has two paid decisions under one key.
- AC5: the owner's budget at $0.01: `budget_exhausted`, 0 calls, matches stay `new`. The
  global cap at $0.01: 9 quick-filtered, 0 calls, 1 stays `new`.
- AC6: `docker kill` after 2 calls; after a restart the task came back once the visibility
  timeout (300 s in the test settings) passed and judged only the remaining matches; 0
  duplicate decisions.
- AC7: with the schedule set to 2 minutes ahead, beat sent `ingest-dou` at 15:28 Kyiv by
  itself and `ingest-remote_ok` at 15:30; both `source_runs` rows carry their task id.
- AC8 (before the review fix to backfill's sources, which changes nothing for collected
  vacancies): a second user with the owner's profile, `enqueue.py backfill`: 194 matches created.
  The user ended with 196 matches (the other 2 most likely from the Remote OK ingest that
  ran at 15:30, a minute later; the worker's logs were not kept): 129 dropped by quick
  filters, 67 model calls in 14 batches ($0.0248), none left `new`, no duplicate decisions.
- AC9: unit tests (five `invalid_output` matches and a batch of 5).
- AC10: ruff, mypy strict, import-linter, 943 unit tests, 112 integration tests.
- AC11: the labelled set judged twice with the cache key; cache share and cost did not
  change measurably (docs/measurements.md).
- AC12: `check_fallbacks.py` with the real keys: both OpenAI models `ok`, Claude `no key`,
  exit 0; with a wrong OpenAI key both `rejected` (HTTP 401), exit 1.

**Not tested:**
- The worker on Windows with `--pool=solo` (only prefork in Docker was run).
- Beat on its real schedule (07:00 and onwards) and ДЦЗ on its working-day schedule.
- Two worker containers at once; the global cap with concurrent runs.
- A real provider timeout reaching the call deadline (unit-tested with a fake).
- The month boundary on real data (unit-tested).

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
evals cost money and are not part of the test suite or CI; Langfuse through OpenTelemetry; calibration against the owner's labels; a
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
| 1 | `invalid_output` matches stay `new` and keep taking places in `limit`; enough of them starve fresh matches | fixed in 9 |
| 2 | Two judging runs for one user at the same time are only made safe by the decision log; no lock yet | fixed in 9 |
| 3 | Quick-filtered matches also take places in `limit` | fixed in 9 |
| 4 | `filtered_out` matches are not re-checked when the profile changes | 11 |
| 5 | ДЦЗ titles are filtered by one global keyword list | 11 |
| 6 | The SSRF guard does not stop DNS rebinding (httpx resolves again when connecting) | 19 |
| 7 | For any other site, the id from a pasted link (`identify`) and from reading it (final URL after redirects) can differ | 11 |
| 8 | A vacancy a user added by hand still goes through the quick filters | 11 |
| 9 | A page skipped as fresh is re-read only after 7 days, so a change shows up late | — |
| 10 | Prompt cache across vacancies is not measured on `gpt-6-luna` in production-like runs (`openai_prompt_cache_key` unused) | key added in 9, no gain on one user; measured again with many users in 16 |
| 11 | work.ua and robota.ua answer with a Cloudflare challenge; they stay off (ADR 07) | — |
| 12 | The labelled set lives outside this repository, so `seed_local.py` fails on a fresh clone | 16 |
| 13 | Cache-write tokens are not stored: about 30 % of input is billed as cache writes (OpenAI dashboard, 2026-12-06); whether writes cost more is not checked | 16 |
| 14 | `judge_decisions.cost_usd` is rounded to 6 decimals, the `llm_usage` line is not; sums differ in the 7th decimal | — |
| 15 | The global cap can be passed by about one batch when runs go at once (each reads the spend at its start) | 19 |
| 16 | A task whose worker was killed runs again only after the visibility timeout (1 h by default) | — |
| 17 | A vacancy with no `content_hash` (stored before hashes) always looks due to `list_due`; the service skips it by its decision, but it takes a place in each page | — |
| 18 | A paid answer is not recorded when its match was deleted or judged by another run meanwhile, so its cost is missing from the month's spend (rare: the per-user lock) | — |
