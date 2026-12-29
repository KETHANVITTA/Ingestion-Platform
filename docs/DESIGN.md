# Design notes

## Scope and shape

One canonical schema (a product catalogue, `backend/canonical_schema.json`) is the contract between ingestion and search.
Sources differ only in *how they map onto it* and *how duplicates are handled*. PostgreSQL is the system of record;
OpenSearch is a derived, rebuildable index.

## Decisions

### Backend: Python + FastAPI
Pipeline code (parsing, fuzzy matching, HTTP connectors) is compact in Python and the same codebase serves API,
workers and scheduler, so there is one language and one image.

### Queue: Redis + Celery (over RabbitMQ)
* The queue only carries **job ids**; all state (status, progress, attempts, checkpoints) lives in PostgreSQL. A lost
  message therefore costs a delay, never data: the scheduler re-enqueues jobs that sit unclaimed or whose worker stopped
  heartbeating, and `claim_job` (a row-locked status transition) makes duplicate deliveries harmless.
* With that design the broker needs no durability guarantees beyond "usually delivers", so Redis (already needed, trivial to run)
  is enough, and RabbitMQ's richer routing and acks would add an operational dependency without removing the need for
  the Postgres state machine.
* Trade-off: Celery's `countdown` retries live in Redis; if Redis is wiped, scheduled retries are lost until the reaper
  re-enqueues them (`JOB_REQUEUE_AFTER_SECONDS`, default 10 min).

### Chunking and checkpoints
Input is streamed (csv module, `ijson` for JSON arrays, line-by-line JSONL) and processed in chunks. **One transaction per
chunk** writes records, audit events, rejected rows, failures, job counters and the checkpoint (the last row processed).
Resume after a crash or retry = skip rows ≤ checkpoint. This is why counters never drift, and it was verified by
`kill -9`-ing a worker mid-job: the job resumed from its checkpoint and ended with exactly the right records.
Trade-off: one job runs in one worker, so a single huge file is not parallelised; parallelism comes from running many jobs.
In exchange, duplicate detection against earlier chunks is exact and ordered.
(API re-reads pages from the start on resume and skips already-processed rows; fine for the page counts expected, not for millions.)

### Validation order
`map → normalise → validate`. Types can only be checked by parsing, so normalisation errors (unparseable date, unknown currency)
are reported as validation issues on that field, and constraint checks (required, range, pattern, enum, length) run on the
normalised value, so `" ab-100 "` passes the SKU pattern after trimming and upper-casing. All problems of a record are reported
together. Invalid records are never dropped: they go to `rejected_records` with the raw input and exact errors.

### Rejected records vs failures
* **Rejected** = the *data* is wrong. Not retried automatically (retrying cannot help); a person edits and reprocesses.
* **Failure** = *processing* went wrong (a bug, an outage, a timeout). Recorded with job, record reference, stage, error,
  timestamp and the payload, retried automatically, and finally dead-lettered.

### Duplicate detection and policy
* **Exact**: configurable key fields (`exact_keys`), normalised (case/whitespace-insensitive), hashed into `dedupe_key`
  with a unique partial index as a safety net against concurrent jobs.
* **Fuzzy**: optional. Records are first *blocked* (e.g. same brand, or the first 3 characters of the name) so there is never an
  all-pairs comparison, then compared with `token_sort_ratio` (order-insensitive, tolerant of case, spacing and typos), averaged over
  the configured fields. **If numeric tokens differ the score is halved**: "Widget 3000" vs "Widget 3001" are 95% similar as strings but
  are different products (found by the tests: a naive threshold merged a whole catalogue of "Item number N" rows).
  Candidate comparisons are capped per block (`FUZZY_MAX_CANDIDATES`).
* Exact matches win over fuzzy ones. Duplicates inside a file are caught the same way (earlier chunks are already in
  PostgreSQL; the current chunk is indexed in memory). First occurrence wins.
* **Policy per source**
  * `skip`: keep the existing record, record the duplicate in the audit trail.
  * `overwrite`: the incoming record replaces the existing one (version + 1).
  * `merge`: field-wise: empty incoming values never erase data, lists are unioned, and on conflicts `merge_prefer` decides
    (`incoming` by default, or `existing` to only fill gaps).
  * If the result equals the existing record the outcome is "skipped (unchanged)" so re-ingesting a file is idempotent.
* Every outcome (created / merged / overwritten / skipped, match type, score, changed fields) is in `audit_events`.
* Limitation: a record's key comes from the source that last wrote it; sources that use different key fields do not
  match each other on exact keys.

### Retry strategy
One policy everywhere: delay = `base × factor^(n−1)`, capped, ±20% jitter (defaults 5 s, ×2, 600 s).
* **HTTP requests** to external APIs: retried inside the connector on network errors, `429` and `5xx` (honouring `Retry-After`, with
  an optional client-side requests-per-second throttle). Other `4xx` are permanent.
* **Jobs**: an unexpected exception rolls back the current chunk and reschedules the job (up to `JOB_MAX_RETRIES`, resumed from the
  checkpoint), then marks it **dead**. Permanent errors (missing file, deleted source, unusable API config, `4xx`) skip straight to dead.
  A worker that dies silently is detected by the heartbeat reaper and treated as a failed attempt.
* **Records**: a failure row has `attempts`, `max_attempts` and `next_retry_at`; the scheduler retries due ones; after
  `FAILURE_MAX_ATTEMPTS` they are **dead**. Retrying replays the stored payload through the same pipeline and moves the job's
  counters from "failed" to the record's real outcome.
* **Manual**: UI/API can retry any job (dead, retrying, cancelled) or failure at any time.
* **Dead-letter view**: dead jobs + dead record failures, each with a retry action.

### Indexing approach (outbox)
Writing to PostgreSQL and OpenSearch cannot be one transaction. Instead:
1. Records are committed to PostgreSQL with `index_state = pending`.
2. The worker then bulk-indexes them and sets `indexed` (document id = record id, so indexing is idempotent).
3. Per-document errors become `index` failures; a whole-request error (cluster down) becomes one failure per chunk.
   Neither fails the job: ingestion keeps working during a search outage.
4. A sweeper in the scheduler indexes any record still `pending` (crash between commit and index, or a long outage), and a reconciler closes index
   failures whose records are now `indexed`.
`POST /api/admin/reindex` marks everything pending to rebuild the index from PostgreSQL.

Index design: versioned index (`records-v1`) behind an alias, strict mapping generated from the canonical schema, a lowercase/ASCII-folding
normaliser so keyword filters are case-insensitive, text fields with a `.keyword` sub-field for exact filters and sorting, multi-field fuzzy full-text
(`name^3`, `brand^2`, `description`) plus a boosted exact SKU match, `⟦ ⟧` highlight markers (rendered by React, so no HTML is injected), terms
aggregations for facets, and a deterministic tie-breaker for stable paging. `from + size` is limited to 10,000 results.

### Scheduling
A `scheduler` process polls PostgreSQL (`FOR UPDATE SKIP LOCKED`, so replicas are safe) for sources whose `next_run_at` is due, using an interval or a 5-field
cron (UTC), instead of Celery beat, because schedules are user data that changes at runtime. A source that is still running is
not started again; the skipped slot is dropped rather than queued.

## Security and operations notes
* The platform API has **no authentication**; put it behind your gateway / SSO. The Compose file disables the OpenSearch security plugin for local use.
* API credentials: prefer `env:NAME` header values (read from the worker's environment); stored literals are masked in responses but are stored in plain text in PostgreSQL.
* Upload filenames are sanitised; files are streamed with a size limit; the UI also type-checks before upload.
* Uploaded files are kept on the `uploads` volume so jobs can resume; add a retention job for production.
* Tables are created idempotently at startup (`init_db`, advisory-locked). Adopt Alembic before the first schema change in production.

## Known limitations
* One global canonical schema (product catalogue); multi-tenant or multi-schema support would need a schema per source.
* No currency conversion beyond a static rate table in the schema file (plug in a rates service for real use).
* Fuzzy matching compares up to `FUZZY_MAX_CANDIDATES` records per block; extremely large blocks lose recall.
* The OpenSearch query tests and the browser/stack end-to-end tests run in CI; see the README for how to run them locally.
