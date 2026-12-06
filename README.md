[![CI](https://github.com/sscarw/apply-pipeline-v2/actions/workflows/ci.yml/badge.svg)](https://github.com/sscarw/apply-pipeline-v2/actions/workflows/ci.yml)

# Apply Pipeline

Collects job vacancies from Ukrainian and remote job sites and judges every new one
against each user's own criteria with an LLM, so a job seeker reads the ten vacancies
worth reading instead of the three hundred that were posted.

- Each criterion has a priority (must, important, nice, exclude) and gets an answer with a
  **quote from the vacancy**; quotes that are not in the text are thrown away.
- The **score is computed in code**, not by the model; clearly unsuitable vacancies
  (wrong region, city, salary or seniority) are dropped by code before any paid call.
- Every model call is **logged with its cost** and never paid for twice; about **$0.0004
  per vacancy** on `gpt-6-luna` ([measurements](docs/measurements.md)).
- Sources are read **politely**: an honest User-Agent, 4 s between requests, a stop on any
  refusal, no anti-bot bypassing ([ADR 07](docs/adr/07-polite-collection-only.md)).

**Status:** version 0.8.0, blocks 1–8 of 21. Collection and judging work end to end from
the command line; background jobs, the web UI and hosting are next ([PLAN.md](PLAN.md)).

## Stack

Python 3.13 · uv · SQLAlchemy 2 (async) + Alembic · PostgreSQL 17 (pgvector) · LangGraph +
Pydantic AI (OpenAI, Anthropic) · httpx · pytest + testcontainers · ruff, strict mypy,
import-linter · GitHub Actions. Coming: Celery + Redis, FastAPI, Terraform on Azure.

## Architecture

```
entrypoints   bootstrap.py (composition root), scripts, later web and workers
    ↓
services      ingest · judging · add a vacancy by hand
    ↓
adapters      db (SQLAlchemy, unit of work) · llm (LangGraph + Pydantic AI) · sources (one per site)
    ↓
domain        vacancy, user, profile, criteria, match, scoring, quick filters, ports
```

A layer imports only the layers below it; import-linter fails CI otherwise. The domain has
no I/O, so services are tested against fakes in memory. Details:
[SPEC.md](SPEC.md); why: [docs/adr/](docs/adr/).

## Run it locally

Needs [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync
cp .env.example .env            # set OPENAI_API_KEY to judge
docker compose up -d            # PostgreSQL on 5434, Redis on 6379
uv run alembic upgrade head
uv run python scripts/seed_local.py              # a user with a profile (needs the labelled set, see below)
uv run python scripts/ingest.py dou remote_ok    # collect (a few minutes for some sources)
uv run python scripts/judge_matches.py --email me@example.com --limit 5   # costs money
```

`seed_local.py` still reads the labelled vacancies from the v1 project next to this
repository, so on a fresh clone it fails until block 16 moves them in (PLAN.md, known
issue 12). Other scripts: [SPEC.md §9](SPEC.md#9-scripts).

## Checks

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest -m "not integration"    # unit
uv run pytest -m integration          # PostgreSQL in Docker through testcontainers
uv run lint-imports
```

All of them run in CI on every push.

## Documents

| File | What it is |
|---|---|
| [SPEC.md](SPEC.md) | the system as it is now |
| [PLAN.md](PLAN.md) | how it is built, block by block, and known issues |
| [CHANGELOG.md](CHANGELOG.md) | what changed in each version |
| [docs/adr/](docs/adr/) | decisions and their reasons |
| [docs/measurements.md](docs/measurements.md) | quality, cost and speed, measured |
| [docs/DESIGN.md](docs/DESIGN.md) | UI design guide |
