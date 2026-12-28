# DocuMind

[![CI](https://github.com/Omar-Azhari/documind/actions/workflows/ci.yml/badge.svg)](https://github.com/Omar-Azhari/documind/actions/workflows/ci.yml)

DocuMind is a review desk for invoices, purchase orders and policy documents. Files go through an
asynchronous pipeline (parse, classify, extract, validate, index). Every extracted field is linked to the
place on the page it came from, a reviewer corrects and approves the result, and only approved data can be
exported. Search and question answering work over the same documents and always cite the page they used.

Everything runs on your own machine and needs no API keys. Extraction is rule-based, retrieval uses
PostgreSQL full-text search plus hashed n-gram vectors, and answers are quoted from the documents. No document
text is sent to an outside service.

All documents in this repository are synthetic. Nothing here is legal, accounting or compliance advice.

![Document workstation: page with evidence highlight, extracted fields and the blocked approval](docs/screenshots/workstation-1440x900.png)

## What it does

- **Upload** PDF and text files in batches. Each file is checked for size, extension, real content type,
  encryption and basic structure before it is stored under a random key. Exact duplicates are detected per
  workspace; you can keep them as a new version instead.
- **Process** files in a separate worker. Jobs live in PostgreSQL with leases, heartbeats, retries with
  backoff and a reaper, so a crashed worker loses no work and a retried job resumes after the last finished
  stage. The inbox shows real stage progress and the reason a job failed.
- **Extract** supplier, invoice and PO numbers, dates, currency, subtotal, tax, total, payment terms and line
  items. Money is exact (integer minor units), ambiguous dates such as `03/04/2026` are flagged instead of
  guessed, and totals are checked against the lines and tax.
- **Review** each field next to its evidence. Reviewers accept, correct (with a reason) or reject fields, and a
  document can only be approved when no blocking issue is left. Edits are stored separately from the raw
  extraction, every action is audited, and concurrent edits are caught with revision checks.
- **Search and ask.** Hybrid search (PostgreSQL FTS plus pgvector, fused with reciprocal rank fusion) returns
  highlighted passages with page citations. Questions get a quoted answer with citations, or "insufficient
  evidence" when nothing supports one. Document text is treated as data; instruction-like text is flagged and
  never followed.
- **Export** approved documents as CSV or JSON. Cells that a spreadsheet could read as a formula are escaped.
- **Evaluate** the pipeline against a versioned synthetic corpus from the UI or the command line. Runs are
  stored with their configuration and per-item results.

Other screens: review queue with assignment and priority, templates (typed field schemas with versions),
workspace settings with roles, retention and a local accounting webhook sandbox.

| Inbox | Ask, with the cited source |
| --- | --- |
| ![Inbox](docs/screenshots/inbox-1440x900.png) | ![Ask](docs/screenshots/ask-1440x900.png) |

## How it fits together

```mermaid
flowchart LR
    browser[Browser] -->|HTTPS, session cookie| web[Next.js web]
    web -->|/api proxy| api[FastAPI API]
    api --> pg[(PostgreSQL + pgvector)]
    api --> s3[(Object storage)]
    api -. wake up .-> redis[(Redis)]
    worker[Worker] --> pg
    worker --> s3
    redis -. wake up .-> worker
```

- **web**: Next.js 16 (App Router) and React 19. Talks only to its own origin; `/api/*` is proxied to the API
  so the session cookie stays first-party.
- **api**: FastAPI with SQLAlchemy 2 and Alembic. Owns auth, permissions and every tenant check.
- **worker**: same Python codebase, separate entry point. Claims jobs with `FOR UPDATE SKIP LOCKED` and runs
  parsing in a child process with a timeout.
- **PostgreSQL** holds everything, including the job ledger and the search index. **Redis** only wakes idle
  workers; without it they poll. **Storage** is the local filesystem or any S3-compatible service (MinIO in
  Docker Compose).

More detail, including the pipeline sequence, the retrieval design and the data model, is in
[docs/architecture.md](docs/architecture.md). Design decisions are recorded in [docs/adr](docs/adr).

## Running it locally

You need Python 3.11 and Node 24. There are two ways to provide PostgreSQL and Redis.

### With Docker

```bash
cp .env.example .env
docker compose up --build
```

Then open http://localhost:3100. The compose file starts PostgreSQL with pgvector, Redis, MinIO, a one-off
migrate-and-seed job, the API, the worker and the web app.

### Without Docker

`scripts/devstack.py` runs PostgreSQL 16 with pgvector (from the `pgserver` wheel) and, optionally, Garnet as
a Redis-compatible server. This is the setup the test suite runs against.

```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt -c backend/requirements.lock   # Windows: .venv\Scripts\pip
.venv/bin/python scripts/devstack.py up

cd backend
../.venv/bin/python -m app.cli migrate
../.venv/bin/python -m app.cli seed          # synthetic workspaces, users and documents
../.venv/bin/uvicorn app.api.main:app --port 8010
```

In two more terminals:

```bash
cd backend && ../.venv/bin/python -m app.worker.main
cd frontend && npm ci && npm run dev         # http://localhost:3100
```

`python -m app.cli reset --yes` wipes the database and storage and seeds again. `devstack.py down` stops
the local services.

### Demo accounts

The sign-in page lists these when `DEMO_MODE=true`. All data is synthetic.

| Account | Password | Role |
| --- | --- | --- |
| `riley.reviewer@documind.test` | `demo-review-2026` | Reviewer in Kestrel Operations and Pinecrest |
| `ada.admin@documind.test` | `demo-admin-2026` | Admin in Kestrel Operations |
| `vik.viewer@documind.test` | `demo-viewer-2026` | Viewer in Kestrel Operations |
| `noor.admin@documind.test` | `demo-pinecrest-2026` | Admin in Pinecrest only |

A quick tour: sign in as Riley, open `inv-halden-0157-mismatch.pdf` from the review queue, click the evidence
link on the total, correct it, approve the document and export it. Then try a question such as "How many
ergonomic task chairs were ordered?" on the Search page.

## Tests

```bash
cd backend
../.venv/bin/ruff check . && ../.venv/bin/ruff format --check .
../.venv/bin/python -m mypy
../.venv/bin/python -m pytest          # integration tests use the documind_test database

cd ../frontend
npm run lint && npm run typecheck && npm run format:check && npm run build
npx playwright test                    # needs the API, worker and web app running; resets the database
```

The Playwright suite covers the main review flow end to end (upload, evidence, correction, approval, CSV
export, search, cited answers, abstention), failure and recovery (invalid, encrypted and corrupt files,
duplicates, retries, stale edits, documents with embedded instructions), role and tenant isolation, the evaluation run,
and screenshots at four viewport sizes.

## Evaluation

```bash
cd backend && ../.venv/bin/python -m app.cli eval
```

This pushes the 22-document corpus in `eval/corpus/v1` through the real pipeline in a sandbox workspace and
writes [eval/results/latest.md](eval/results/latest.md). Current results:

| Metric | Value |
| --- | --- |
| Classification accuracy | 20 / 22 (0.909) |
| Field precision / recall | 1.0 / 0.89 |
| Hybrid retrieval recall@1 / recall@5 | 0.933 / 1.0 |
| Answerable questions answered correctly | 5 / 5 |
| Unanswerable questions abstained | 3 / 3 |

The corpus is small and the extraction rules were written against it, so treat these numbers as a regression
check rather than a measure of accuracy on real documents. The two scanned documents fail on purpose when
Tesseract is not installed. Method and caveats: [docs/evaluation.md](docs/evaluation.md).

## Configuration

All settings are environment variables; [.env.example](.env.example) lists them with safe defaults. The ones
that matter most:

| Variable | Default | Notes |
| --- | --- | --- |
| `DATABASE_URL` | dev stack on `:54329` | PostgreSQL with the `vector` extension |
| `REDIS_URL` | dev stack on `:63790` | optional |
| `STORAGE_BACKEND` | `filesystem` | `s3` with `S3_*` settings for MinIO or S3 |
| `SECRET_KEY`, `COOKIE_SECURE` | dev values | must be set in production; the app refuses to start otherwise |
| `OCR_PROVIDER` | `auto` | uses Tesseract if it is installed |
| `EMBEDDINGS_PROVIDER` | `hashing` | `none` turns vector search off and keeps full-text search |

## Limitations

- The extraction rules target the layouts in the synthetic corpus. Real supplier documents would need more
  rules and a larger labelled set to measure them.
- Confidence scores are heuristics built from extraction signals, not calibrated probabilities. The UI says so.
- OCR depends on a local Tesseract install and has not been exercised on the machine this was built on.
- Vectors are hashed word and character n-grams, not learned embeddings. They help with spelling variants and
  partial identifiers, not with meaning.
- The Docker images and compose file are written but have not been run on the development machine (no
  Docker there). The native setup is the tested path.
- No real deployment, SSO, malware scanning service or penetration test. See
  [docs/security.md](docs/security.md) for the threat model and known gaps.

## Docs

- [Architecture](docs/architecture.md): processes, pipeline sequence, retrieval and evidence, data model
- [Decisions](docs/adr): extraction strategy, job ledger, money and dates, retrieval, viewer, sessions
- [Security](docs/security.md): threat model, tenant isolation, privacy and retention
- [Operations](docs/operations.md): deployment, health checks, backups, troubleshooting
- [Evaluation](docs/evaluation.md): corpus, metrics, normalisation, how to reproduce
- [API](docs/api.md): authentication and request examples; the live OpenAPI UI is at `/api/docs`
- [Status](docs/status.md): what is implemented and how it was checked

## License

MIT, see [LICENSE](LICENSE).
