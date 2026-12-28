# Architecture

## Processes

| Process | Code | Role |
| --- | --- | --- |
| web | `frontend/` | Next.js App Router UI. Calls only its own origin; `next.config.ts` proxies `/api/*` to the API and sets the CSP and security headers. |
| api | `backend/app/api` | FastAPI. Sessions, CSRF, permissions, tenant checks, uploads, review, search, exports. |
| worker | `backend/app/worker` | Claims ingestion, reprocess, evaluation and webhook jobs from PostgreSQL and runs them. |

PostgreSQL 16 with pgvector stores all state, including jobs and the search index. Redis is optional: the API
publishes a "work available" message after enqueueing and idle workers wake up on it; otherwise they poll every
few seconds. Files live in object storage (`app/adapters/storage.py`): the local filesystem for development,
S3 or MinIO for anything shared.

Code is split by responsibility rather than by layer type:

```
backend/app/
  api/        routers, request/response schemas, auth and permission dependencies
  core/       settings, logging with redaction, errors, password hashing, signed URLs, rate limits
  db/         SQLAlchemy models and session handling
  adapters/   storage (filesystem or S3), queue doorbell, OCR, embeddings
  domain/     uploads, parsing, pipeline, extraction, validation, review, search, qa, exports,
              evaluation, templates, retention, webhooks
  worker/     claim loop, heartbeat thread, graceful shutdown
  fixtures/   generator for the synthetic documents and the evaluation corpus
```

## Ingestion pipeline

```mermaid
sequenceDiagram
    autonumber
    participant U as Reviewer
    participant A as API
    participant S as Storage
    participant D as PostgreSQL
    participant R as Redis
    participant W as Worker
    participant P as Parser process

    U->>A: POST /documents (multipart)
    A->>A: limits, extension, magic bytes, encryption, structure
    A->>D: duplicate check by sha256 within workspace
    A->>S: put ws/{ws}/doc/{random}/original
    A->>D: document, version, ingestion job (one transaction)
    A-->>R: publish wake-up
    A-->>U: 202 with per-file result
    R-->>W: wake-up (or poll interval elapses)
    W->>D: claim job (FOR UPDATE SKIP LOCKED), lease starts
    loop every few seconds
        W->>D: heartbeat, extend lease
    end
    W->>P: parse in child process (timeout, memory cap on POSIX)
    P-->>W: text, word boxes, page images
    W->>D: stage attempt: parse ok
    W->>W: classify, extract, validate, index
    W->>D: fields with evidence, issues, chunks and vectors
    W->>D: finalize: status ready or needs_review, job done
    U->>A: GET /documents (poll while work is in flight)
    A-->>U: stage progress, issues, failure reason
```

Stages are `parse, classify, extract, validate, index, finalize` (`app/domain/pipeline/jobs.py`). Each one is
recorded as a stage attempt with timing and error. Rules that make the pipeline safe to retry:

- A job is claimed by exactly one worker at a time. A worker that stops heartbeating loses its lease; the
  reaper (in every worker, and `python -m app.cli reap`) puts the job back in the queue or fails it once the
  attempt budget is spent.
- Completed stages are skipped on retry, so a failure in `index` does not re-run extraction.
- Retries use exponential backoff with jitter. Permanent failures such as a corrupt PDF fail immediately with
  a stable error code; the UI shows the stage and reason and offers a manual retry.
- Graceful shutdown (SIGTERM, Ctrl+C) finishes or releases the current job without spending an attempt.
- Enqueueing is idempotent per document version, and reprocessing with a new template version creates a new
  extraction run instead of overwriting the previous one.

## Extraction and evidence

The deterministic extractor (`app/domain/extraction/deterministic.py`) works on the words and coordinates that
pdfplumber produces. Each field keeps:

- the typed value (money as `{amount, minor, currency}`, dates as ISO strings, quantities as decimal strings),
- the raw text it was read from,
- evidence: page number, character offsets into that page's text, and word boxes when the text came from the
  PDF text layer or OCR,
- a confidence score with the signals that produced it, and the extractor and template version.

Plain-text uploads have offsets but no boxes, so the viewer marks the passage in the text view instead of
drawing rectangles. When two places in a document give different values for the same field (a stated total
that disagrees with the line items, for example), both are kept as alternatives and the field gets a
`conflicting_values` issue. Reviewer edits are stored in `review_edits` and as the field's current value; the
raw extraction columns are protected by a database trigger.

Validation (`app/domain/validation.py`) runs after extraction and after every edit: required fields, types,
currency consistency, quantity times unit price per line, line items against the subtotal,
`subtotal + tax = total`, and date ordering. Errors
block approval; warnings do not.

## Retrieval and answers

```mermaid
flowchart TB
    q[Query and filters] --> lex[Full-text search<br/>tsvector, ts_rank_cd]
    q --> vec[Vector search<br/>pgvector cosine]
    lex --> rrf[Reciprocal rank fusion, k = 60]
    vec --> rrf
    rrf --> hits[Passages with page, offsets, highlights]
    hits --> ext[Ask: pick the best supporting line<br/>quote it verbatim]
    ext --> check[Check the quote against the stored chunk]
    check -->|valid| ans[Answer with citations]
    check -->|none valid or weak support| abst[Insufficient evidence]
```

- Documents are split into page-bounded chunks that keep their start and end offsets, so every hit maps back to
  an exact page and span. A citation link opens the document at that page with the span highlighted.
- Every query filters on `workspace_id` in SQL, for both the chunk and its document.
- Ties are broken by title, page and chunk index, so the same query always returns the same order.
- Answers are a single line copied from a retrieved passage. If no line covers enough of the question's
  content terms, the answer is "insufficient evidence" with the reason.
- Passages that look like instructions to automated systems are flagged on the document and are never returned
  as an answer line.

## Data model

```mermaid
erDiagram
    workspaces ||--o{ memberships : has
    users ||--o{ memberships : has
    users ||--o{ sessions : has
    workspaces ||--o{ documents : owns
    documents ||--o{ document_versions : "immutable versions"
    document_versions ||--o{ pages : has
    document_versions ||--o{ ingestion_jobs : "processed by"
    ingestion_jobs ||--o{ job_stage_attempts : records
    templates ||--o{ template_versions : has
    document_versions ||--o{ extraction_runs : has
    template_versions ||--o{ extraction_runs : uses
    extraction_runs ||--o{ extracted_fields : produces
    extracted_fields ||--o{ review_edits : "changed by"
    documents ||--o{ comments : has
    document_versions ||--o{ chunks : "indexed as"
    questions ||--o{ answers : has
    answers ||--o{ citations : has
    chunks ||--o{ citations : "cited by"
    eval_datasets ||--o{ eval_runs : has
    eval_runs ||--o{ eval_item_results : has
    workspaces ||--o{ exports : has
    workspaces ||--o{ integrations : has
    integrations ||--o{ webhook_deliveries : sends
    workspaces ||--o{ audit_events : logs
```

Notes on the schema (`backend/migrations/versions/0001_initial_schema.py`):

- Every tenant-owned table carries `workspace_id`, and every query in the API goes through a dependency that
  resolves the workspace from the URL and checks membership. A non-member gets 404, not 403, so workspace slugs
  cannot be probed.
- `document_versions` are immutable. The SHA-256 of each upload is indexed per workspace for de-duplication;
  keeping a duplicate as a new version adds a row instead of replacing one.
- Money is stored as `bigint` minor units plus an ISO 4217 code. Timestamps are `timestamptz` in UTC.
- `documents.revision` and `extracted_fields.revision` are integers checked on every write. A stale write gets
  `409 stale_revision` and the UI offers to load the latest state.
- `chunks` store the text, page, offsets, a generated `tsvector` column and a `vector(256)` embedding with the
  name of the model that produced it.
- `audit_events` records actor, action, entity, a small JSON payload and the request id. A trigger rejects
  updates and deletes; the only exception is a retention purge that sets a session flag first.
