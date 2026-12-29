# Intake: enterprise data integration & search platform

Ingest product data from CSV / JSON uploads and REST APIs, validate it, normalise it to one canonical schema,
detect duplicates, index it in OpenSearch, and search it from a web UI. Every failure is recorded, retried with
exponential backoff, and surfaced in the UI.

```
docker compose up --build        # UI on http://localhost:8080
```

| | |
|---|---|
| **Backend** | Python 3.12, FastAPI, SQLAlchemy 2, Celery |
| **Frontend** | React 18 + TypeScript (Vite), served by nginx |
| **Data** | PostgreSQL 16 (system of record), OpenSearch 2.17 (search index), Redis 7 (queue) |
| **Everything else** | Docker Compose, GitHub Actions, structured JSON logs, a health endpoint on every service |

## Architecture

```mermaid
flowchart LR
  user([Browser]) --> web["frontend<br/>nginx + React"]
  web -- "/api" --> api["api<br/>FastAPI"]
  api -- "enqueue job" --> redis[(Redis)]
  api <--> pg[(PostgreSQL<br/>jobs, sources, mapping rules,<br/>records, rejected, failures, audit)]
  sched["scheduler<br/>due sources, reaper,<br/>auto-retry, index sweeper"] --> redis
  sched <--> pg
  redis --> worker["worker x N<br/>Celery"]
  worker <--> pg
  worker -- "bulk index" --> os[(OpenSearch)]
  worker -- "paginated, authenticated,<br/>rate-limited" --> ext["external REST APIs"]
  api -- "search" --> os
  api -- "uploads (shared volume)" --- worker
```

### What happens to a record

```mermaid
flowchart TD
  src["file row / API item"] --> map["map fields<br/>(mapping rules)"]
  map --> norm["normalise<br/>ISO dates, USD, kg, trim/case"]
  norm --> val{"validate<br/>required, type, format, range"}
  val -- invalid --> rej[("rejected_records<br/>+ exact errors<br/>reviewable, editable, reprocessable")]
  val -- valid --> dup{"duplicate?<br/>exact key, then fuzzy"}
  dup -- no --> create["create record"]
  dup -- yes --> pol{"source policy"}
  pol -- skip --> skip["keep existing"]
  pol -- merge --> merge["fill gaps, update changes"]
  pol -- overwrite --> over["replace"]
  create & merge & over --> pg[("PostgreSQL<br/>index_state = pending")]
  pg --> idx["bulk index to OpenSearch<br/>index_state = indexed"]
  map -. "unexpected error" .-> fail[("failures<br/>stage, ref, error, payload<br/>auto-retry with backoff, then dead letter")]
  idx -. "error" .-> fail
```

A job processes its input in **chunks** (default 500 records). Each chunk's data, counters and checkpoint are
committed in one transaction, so a crashed or retried job resumes exactly where it stopped, with no double counting.

## Demo walkthrough

```bash
docker compose up --build -d --wait          # first start pulls images and takes a few minutes
docker compose --profile demo run --rm seed  # or: python scripts/seed_demo.py
```

Open **http://localhost:8080**. The seed script creates four sources and ingests the sample data:

| Source | Input | What it demonstrates |
|---|---|---|
| Supplier A (CSV) | `sample-data/supplier_a.csv`, 94 rows | `$` prices, pounds, `MM/DD/YYYY`, `Y/N` flags; 3 exact + 2 fuzzy duplicates skipped; 8 invalid rows rejected; a near-miss (same name, different model number) correctly kept |
| Supplier B (JSON) | `sample-data/supplier_b.json`, 70 items | nested fields, EUR prices, grams; 27 **merged** into supplier A's records; 3 rejected |
| Supplier C (JSONL) | `sample-data/supplier_c.jsonl`, 7 lines | canonical field names (no mapping), **overwrite** policy, one malformed line rejected |
| Partner API (mock) | `mock-api` service | API key header from the environment, page pagination, a client-side rate limit, a one-off `503` that is retried; GBP prices, ounces |

Result: **151 records** and 12 rejected records.

1. **Search**: try `wireless mouse` (also `wirless mouse`: typos are tolerated), filter by brand/category/price/rating,
   release-date range, sort, click a hit for its normalised fields and full history.
2. **Jobs**: each job shows an outcome bar (created / updated / skipped / rejected / failed), chunk progress and attempts.
3. **Failures → Rejected records**: see the exact validation errors, *Fix…* the source data, *Save and reprocess*.
4. **Sources → Partner API → Run now**: a second run is idempotent (everything "skipped": unchanged). Edit the source
   to add a schedule (every N seconds or cron).
5. **See failure handling**: `docker compose stop opensearch`, upload a file. Records still land in PostgreSQL and the job
   completes; index failures appear under *Failures* and retry with backoff. `docker compose start opensearch` and the
   records are indexed automatically (index sweeper) and the failures close themselves. To see the dead-letter queue,
   `docker compose stop mock-api`, run *Partner API (mock)* from Sources, and watch the job retry 3 times with backoff and
   then appear under *Failures → Dead letter*. `docker compose start mock-api`, then **Retry job** resumes it.
6. **Large files**: `make large-csv` (500k rows), upload it, and watch chunk progress. Files are streamed to disk, never held in memory.

API docs: http://localhost:8000/docs (Swagger) · spec: [`docs/openapi.json`](docs/openapi.json).

## Using it

**Sources** define how data is read: mapping rules (source field, as a dot path like `pricing.amount` → canonical
field, with defaults and constants), the matching keys for duplicates, the policy (`skip`, `merge`, `overwrite`), and for
APIs the URL, headers, pagination (`page`, `offset`, `cursor`, `link_header`), rate limits and schedule.
Secrets: set a header value to `env:NAME` and the worker reads it from its environment; literal header values are
masked in API responses.

**The canonical schema** is [`backend/canonical_schema.json`](backend/canonical_schema.json): fields, types,
constraints, normalisation, and search behaviour in one place. It drives validation, the OpenSearch mapping, and the UI.
To add a field, add it there and restart; new fields are added to the OpenSearch mapping additively and
`POST /api/admin/reindex` re-indexes existing records.

### Main endpoints

| | |
|---|---|
| `POST /api/sources`, `PUT/DELETE /api/sources/{id}` | configure sources and mapping rules |
| `POST /api/sources/{id}/upload` | upload CSV/JSON/JSONL (streamed), returns a job |
| `POST /api/sources/{id}/run` | run an API source now |
| `GET /api/jobs`, `GET /api/jobs/{id}` | progress, counters, retries |
| `POST /api/jobs/{id}/retry` · `/cancel` · `/retry-failures` | manual control |
| `GET /api/failures` · `POST /api/failures/retry` | processing failures |
| `GET /api/dead-letter` | jobs and records that exhausted their retries |
| `GET /api/rejected` · `PATCH` · `POST /api/rejected/reprocess` | review and reprocess invalid records |
| `POST /api/search` | full text + `eq` / `in` / `range` / `exists` filters, sort, pagination, facets |
| `GET /health`, `GET /health/ready` | liveness / readiness (Postgres, Redis, OpenSearch) |

Every service exposes health: `api` `/health`, `worker` and `scheduler` `:8081/health`, `frontend` `/healthz`,
`mock-api` `/health`, plus native checks on Postgres, Redis and OpenSearch. Logs are one JSON object per line with
`service`, `request_id` / `job_id`.

## Configuration

All via environment variables (see [`.env.example`](.env.example) and `backend/app/config.py`).

| Variable | Default | Meaning |
|---|---|---|
| `DEFAULT_CHUNK_SIZE` | 500 | records per transaction / progress step |
| `JOB_MAX_RETRIES` | 3 | job retries before dead letter |
| `FAILURE_MAX_ATTEMPTS` | 4 | retries per failed record before dead letter |
| `BACKOFF_BASE_SECONDS` / `BACKOFF_FACTOR` / `BACKOFF_MAX_SECONDS` | 5 / 2 / 600 | delay = base × factor^(n-1), capped, ±20% jitter |
| `JOB_STALE_AFTER_SECONDS` | 120 | a running job with no heartbeat is presumed dead and rescheduled |
| `MAX_UPLOAD_BYTES` | 5 GiB | upload limit |

Scale workers with `docker compose up -d --scale worker=3`.

## Tests

| Suite | Command | Needs |
|---|---|---|
| Backend unit + integration (186) | `cd backend && pytest` | PostgreSQL and Redis (`TEST_DATABASE_URL`, `REDIS_URL`) |
| …plus real OpenSearch search tests (11) | `OPENSEARCH_URL=http://localhost:9200 pytest -m opensearch` | OpenSearch |
| API end-to-end through the real stack | `E2E_BASE_URL=http://localhost:8080 pytest tests/e2e` | `docker compose up` |
| Frontend (37) | `cd frontend && npm test` | nothing |
| Browser end-to-end | `cd e2e && npx playwright test` | `docker compose up` |

Backend tests cover validators, normalisers, duplicate logic, the REST connector (pagination, auth, 429/5xx),
the query builder, and the whole pipeline: chunking, checkpoint resume, retries, dead letter, rejected reprocessing,
scheduler, reaper, plus the documented demo data set with exact expected counts.

CI (`.github/workflows/ci.yml`): lint (ruff, eslint, tsc, OpenAPI freshness) → backend tests with PostgreSQL, Redis
and OpenSearch service containers → frontend tests/build → Docker images (pushed to GHCR on `main`) → full-stack
end-to-end tests → optional SSH deploy of the pushed images on `main`
(set repo variable `DEPLOY_ENABLED=true` and secrets `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_PATH`).

## Repository layout

```
backend/            FastAPI app, Celery worker + scheduler, pipeline, tests
  app/pipeline/     readers, mapping, normalize, validation, dedupe, processor, runner, failure_retry
  app/connectors/   REST API connector
  app/search/       OpenSearch backend, query builder, outbox indexing
frontend/           React + TypeScript UI (+ Dockerfile, nginx.conf)
mock-api/           mock partner API for the demo
e2e/                Playwright browser tests
sample-data/        CSV / JSON / JSONL samples + demo source configurations
scripts/            seed, sample-data and large-file generators, OpenAPI export
docs/               DESIGN.md, openapi.json
```

See **[docs/DESIGN.md](docs/DESIGN.md)** for the key decisions and known limitations.
