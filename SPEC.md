# Specification

What the system is **now**. [PLAN.md](PLAN.md) is how it got built and what comes next;
[docs/adr/](docs/adr/) is why things are the way they are. A change that makes this file
untrue updates it in the same commit.

Version: **0.8.0** (blocks 1–8 of PLAN.md).

## 1. What the system does

Apply Pipeline collects job vacancies from Ukrainian and remote job sites, keeps one shared
catalogue of them, and judges every new vacancy for every user against that user's own
criteria. A user sees a feed of vacancies with a score, the reasons behind it (a quote from
the vacancy for every criterion) and a status they move along a hiring funnel.

Today the system runs as scripts against a local PostgreSQL: there is no web UI, no
background worker and no hosting yet (PLAN.md, blocks 9, 10 and 19).

## 2. Locked decisions

Not reopened unless the owner says so. Each has a record in [docs/adr/](docs/adr/).

| # | Decision |
|---|---|
| 1 | Layered architecture, ports and adapters; import-linter enforces `entrypoints → services → adapters → domain` |
| 2 | LangGraph runs the judge's steps; Pydantic AI makes the model call with typed output |
| 3 | Many users: one shared vacancy catalogue, a match per user and vacancy, versioned profiles |
| 4 | The model answers met / not met / unknown per criterion with a quote; the score is computed in code |
| 5 | Every paid judge call is logged with its cost; the same key is never paid for twice |
| 6 | Judge model: `gpt-6-luna`, fallback `gpt-5.6-luna` (+ Claude Haiku with a key); fallback only on availability errors |
| 7 | Polite collection only: honest User-Agent, ≥ 4 s per host, stop on refusal, never bypass anti-bot protection |
| 8 | Clearly unsuitable vacancies are dropped by code before the paid judge |
| 9 | Archive only after a healthy run; a changed vacancy is re-judged, a status the user chose is kept |
| 10 | Way of working: SPEC/PLAN/ADR/CHANGELOG in the repo, one block at a time, straight to `main` with green CI |
| 11 | Background jobs: Celery + Redis |
| 12 | UI: React + TypeScript + Vite, served by FastAPI from one origin; API-first backend |
| 13 | Hosting: Azure, every resource in Terraform |

## 3. Repository layout

```
src/apply_pipeline/
  domain/        entities, rules and ports; imports nothing from the project
  adapters/
    db/          SQLAlchemy tables, mappers, repositories, unit of work
    llm/         judge graph, agent, prompts, evidence check, model setup
    sources/     polite HTTP client, one adapter per job site, link reader, SSRF guard
  services/      use cases: ingest, judging, adding a vacancy by hand
  entrypoints/   composition root (bootstrap.py); web/static holds design tokens
  config.py      every setting, read from the environment by pydantic-settings
migrations/      Alembic
scripts/         command-line entry points (section 9)
tests/unit       fast, no I/O; services run against fakes (tests/unit/services/fakes.py)
tests/integration  real PostgreSQL in Docker through testcontainers
docs/            DESIGN.md, adr/, measurements.md
Dockerfile       one image for every process; the command picks it (today a script)
```

## 4. Configuration

All settings live in `src/apply_pipeline/config.py` (`Settings`), read from the environment
and `.env`; `.env.example` lists them. Only `DATABASE_URL` and `REDIS_URL` are required.
`OPENAI_API_KEY` is required to build the judge; `ANTHROPIC_API_KEY` adds a third model.
Lists are JSON (`DOU_FEED_URLS='["https://..."]'`). Collection settings: enabled sources,
search URLs and page limits per source, `SOURCE_DELAY_SECONDS` (4), `VACANCY_ARCHIVE_DAYS`
(30), `VACANCY_DETAILS_FRESH_DAYS` (7), `LINK_MAX_BYTES` (3 MB), `LINK_MAX_REDIRECTS` (3).

Local services come from `docker-compose.yml`: PostgreSQL 17 with pgvector on
`127.0.0.1:5434`, Redis 7 on `127.0.0.1:6379` (not used by the code yet).

## 5. Domain

- **Vacancy** (`domain/models.py`): source, external id, URL, title, company, description,
  published at, location, salary text. Its key is `"<source>:<external_id>"`.
  `content_hash` covers the fields that matter to the judge, so a vacancy is "changed"
  only when one of them changes.
- **Source** (`domain/transitions.py`): `djinni`, `dou`, `work_ua`, `robota_ua`,
  `happy_monday`, `remote_ok`, `dcz`, and `web` (any other site, added by a user).
- **User** (`domain/user.py`): id, e-mail (lower-cased), language (`uk`/`en`), monthly
  budget (USD, default 1.00, not enforced yet), active flag.
- **CandidateProfile** (`domain/profile.py`): desired roles, years of experience (0–60),
  skills, work formats (remote/office/hybrid; office and hybrid need a city), minimum
  salary, and up to 30 **criteria**. A change makes a new version (`revise`); old versions
  stay, so a score always says which version it was made for.
- **Criterion** (`domain/criteria.py`): id, text, priority — `must`, `important`, `nice`,
  `exclude`, `ignore`. The judge answers each with `met`, `not_met` or `unknown`; `met` and
  `not_met` need a quote from the vacancy.
- **Score** (`domain/scoring.py`): `must` not met or `exclude` met blocks the match
  (score 0, `blocked_by` names the criteria). Otherwise weights are must 3, important 2,
  nice 1; met earns the full weight, unknown half, not met nothing; the score is the
  percentage, rounded half up in integer arithmetic. A criterion the judge skipped counts
  as unknown. Low confidence: more than half of the scored criteria unknown.
- **Match** (`domain/match.py`): one user and one vacancy, with a status, a status history,
  a score with the profile version it was made for, "vacancy changed at", and
  `score_stale` (the vacancy changed after scoring; only a scored match can be stale).
- **Statuses** (`domain/transitions.py`): `new → filtered_out | judged` (by the system);
  `judged → shortlisted | dismissed`, `filtered_out → shortlisted`,
  `shortlisted → applied | dismissed`, `dismissed → shortlisted`,
  `applied → interview | rejected`, `interview → offer | rejected` (by the user).
  `Match.rescore` may move a stale `judged`/`filtered_out` match to the other system status
  outside this table, with a recorded reason; a status the user chose is never changed.
- **Ports** (`domain/ports.py`): repositories (vacancies, users, profiles, matches, judge
  decisions, source runs), `UnitOfWork`, `VacancySource`, `VacancyLinkReader`,
  `VacancyJudge`.

## 6. Database

PostgreSQL through SQLAlchemy 2 async (psycopg 3); schema changes only through Alembic.

| Table | Holds | Notes |
|---|---|---|
| `vacancies` | the shared catalogue | unique (`source`, `external_id`); `content_hash`, `last_seen_at`, `archived_at`, `content_checked_at`; index (`source`, `last_seen_at`) |
| `users` | accounts | |
| `candidate_profiles` | one row per profile version | unique (`user_id`, `version`); the profile is JSONB `data` |
| `matches` | user × vacancy | unique (`user_id`, `vacancy_id`); score columns, `blocked_by`, `vacancy_changed_at`, `score_stale` |
| `match_status_changes` | status history of a match | from, to, when, reason |
| `judge_decisions` | every judge call, paid or not | key (`match_id`, `profile_version`, `prompt_version`, `vacancy_hash`); unique among successes; model, tokens, cache reads, cost |
| `source_runs` | one row per source per ingest run | counts, errors, blocked flag |

Repositories never commit; the unit of work does. A repository reads and writes domain
objects only (`adapters/db/mappers.py`).

## 7. Vacancy collection

### 7.1 Politeness (`adapters/sources/http.py`)

One shared `httpx` client with the User-Agent
`apply-pipeline/0.1 (+https://github.com/sscarw/apply-pipeline-v2)` — never a person's
e-mail. At least `SOURCE_DELAY_SECONDS` between two requests to the same host. One retry on
5xx. 401, 403, 429 and a Cloudflare challenge (`cf-mitigated: challenge`) raise
`SourceBlockedError`: the source stops for this run and the batch is marked blocked. No
proxies, no captcha solving, no browser or TLS impersonation (ADR 07). Every adapter
follows the site's robots.txt; what each site allows is written in its module docstring.

### 7.2 Sources

| Source | How | Enabled |
|---|---|---|
| Djinni | JSON-LD on search result pages | yes |
| DOU | category RSS feeds (full description; company, salary, cities from the title) | yes |
| Happy Monday | category pages for ids, one page per vacancy for details | yes |
| Remote OK | public JSON API, one request per run; text repaired from double encoding | yes |
| ДЦЗ (State Employment Service) | daily ~117 MB XML from data.gov.ua, streamed; titles filtered by `DCZ_KEYWORDS` | yes |
| work.ua | search pages + one page per vacancy | no: Cloudflare challenge |
| robota.ua | internal JSON API | no: Cloudflare challenge on the site |

An adapter returns a `SourceBatch`: vacancies, ids it saw but did not read (`seen_ids`),
skipped pages, errors, and whether it was blocked. A batch is healthy when it was not
blocked, had no errors and saw something.

### 7.3 Ingest (`services/ingest.py`, `scripts/ingest.py`)

For each enabled source, one after another:

1. read the ids of this source whose page was read in the last `VACANCY_DETAILS_FRESH_DAYS`
   (short transaction) and pass them to the adapter as `known_ids`; sources that read one
   page per vacancy skip those pages and report them in `seen_ids`;
2. fetch, with no transaction open;
3. in one transaction:
   - upsert every vacancy by content hash: `inserted`, `unchanged` or `updated`;
   - a new vacancy becomes a `new` match for every active user with a profile;
   - an updated one marks its non-new matches as changed, and scored matches in
     `judged`/`filtered_out`/`shortlisted` as `score_stale`;
   - `seen_ids` only move `last_seen_at` (and bring an archived vacancy back);
   - after a **healthy** run, this source's vacancies not seen for `VACANCY_ARCHIVE_DAYS`
     are archived;
   - the run is written to `source_runs`.

A failing source does not stop the others. The script prints one line per source, marks
a source that is unhealthy several runs in a row, and exits with 1 if any run was
unhealthy.

### 7.4 Adding a vacancy by hand (`services/add_vacancy.py`, `scripts/add_vacancy.py`)

- **By link:** `LinkReader` routes known sites to their adapter's parser and reads any other
  site's schema.org JobPosting. Before any request the link must be http(s), default port,
  no login, and resolve only to public addresses (`safe_url.py`, SSRF guard); redirects are
  followed by hand, at most 3, each checked again; at most 3 MB. A failure returns a
  reason (`unsupported_link`, `blocked`, `not_found`, `no_vacancy`, `failed`) so the user
  can paste the text instead. The vacancy is upserted like a collected one.
- **By text:** the link only gives the key (`identify`); the pasted text (≤ 30 000 chars)
  never overwrites a stored vacancy.

Either way the user gets a `new` match, judged on the next judging run.

## 8. Judging

### 8.1 Service (`services/judging.py`, `scripts/judge_matches.py`)

`judge_new_matches(user_id, limit)` takes the user's `new` matches of non-archived
vacancies, then fills the remaining places in `limit` with stale ones, oldest change first.

1. **Read** (one short transaction): each match first goes through the quick filters
   (8.2); a failing one gets score 0 with the filters as `blocked_by`, with no model call
   and no decision row, committed at once. A match already attempted under the same key
   (8.4) is skipped.
2. **Call the model** with no transaction open.
3. **Write** in a new transaction per match: re-read it, record the decision, apply the
   score (`record_score` for new, `rescore` for stale), commit.

`unavailable` and `rejected` stop the run (the next calls would fail the same way);
`invalid_output` is recorded and the match waits for a manual re-judge.

### 8.2 Quick filters (`domain/prefilter.py`)

Code, not a prompt; each returns a tag for `blocked_by`:

- `filter:region` — remote only for regions that exclude Ukraine (US, UK, Canada, LatAm…);
- `filter:office` — office/hybrid in another city, or the user wants remote only (city
  names in Ukrainian, English and Russian spellings);
- `filter:salary` — the highest stated amount in the user's currency, brought to a month
  (year ÷ 12, hour × 160, day × 21, week × 4.33), is below the minimum; "від X" passes;
- `filter:level` — senior/lead/architect title and fewer than 3 years of experience.

### 8.3 Judge (`adapters/llm/`)

A LangGraph graph `prepare → call_model → finalize | fail_open`. The Pydantic AI agent
gets the rules (`prompts/judge_v2.md`), the user's profile and criteria
(`prompts/judge_v2_profile.md.j2`) in the user's language, and the vacancy. Descriptions
over 6 000 characters keep the first two thirds and the last third. Output is typed
(`JudgeOutput`: an answer per criterion and a summary), one retry on invalid output,
temperature 0, reasoning effort `none`.

Every quote is checked against the text the model saw (`evidence.py`); an answer with a
quote that is not there, or for an unknown criterion, is discarded and the criterion
counts as unknown.

Models: `FallbackModel(gpt-6-luna → gpt-5.6-luna → claude-haiku-5-5 if keyed)`, switching
only on 429, 5xx and connection errors. Any other 4xx is our bug and becomes `rejected`
(ADR 06). Measured cost: ≈ $0.0004 per vacancy (docs/measurements.md).

### 8.4 Decision log

Every call is stored in `judge_decisions` with model, tokens, cache reads and cost
(genai-prices). The key is (match, profile version, prompt version, vacancy hash): a
success or an `invalid_output` under the same key is never paid for again; `unavailable`
and `rejected` cost nothing and are retried. A new profile version, prompt version or
vacancy text makes a new key.

## 9. Scripts

| Script | Does |
|---|---|
| `ingest.py [sources…]` | section 7.3 |
| `judge_matches.py --email --limit` | judges a user's matches with the real model (costs money) |
| `add_vacancy.py --email --url [--title --company --text-file]` | section 7.4 |
| `fetch_sources.py [sources…]` | fetches and prints, stores nothing |
| `judge_sample.py` | judges the labelled set and prints agreement and cost |
| `seed_local.py` | the owner's user, profile, labelled vacancies and matches |
| `my_profile.py` | the owner's real profile as test data |
| `check_infra.py` | checks PostgreSQL, pgvector and Redis are reachable |

The labelled set (`labelled_full.json`) still lives in the v1 project next to this
repository (PLAN.md, block 16 moves it in).

## 10. Quality gates

`ruff check`, `ruff format --check`, `mypy` (strict, over src, scripts, tests,
migrations), unit tests, integration tests (PostgreSQL in Docker), `lint-imports`. All run
in GitHub Actions on every push (`.github/workflows/ci.yml`) and locally through
pre-commit (ruff, mypy, file hygiene, private-key detection).
