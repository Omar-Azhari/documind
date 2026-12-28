# Operations

## Deploying

DocuMind is three containers built from this repository plus managed infrastructure:

| Component | Image | Needs |
| --- | --- | --- |
| API | `backend/Dockerfile` (build context: repo root) | PostgreSQL, storage, optionally Redis |
| Worker | same image, command `python -m app.worker.main` | PostgreSQL, storage, optionally Redis |
| Web | `frontend/Dockerfile`, build arg `API_ORIGIN` | the API on a private network |
| PostgreSQL 16+ | managed service | `vector` extension available |
| Object storage | S3 or any S3-compatible service | a private bucket |
| Redis 7 | optional | used for worker wake-ups and shared rate limits |

`docker-compose.yml` wires all of this together for a single machine. For a real deployment:

1. Put the web container behind a TLS-terminating proxy or load balancer. Only the web container needs to be
   public; the API is reached through the web app's `/api` proxy.
2. Set `APP_ENV=production`, a random `SECRET_KEY` (48+ bytes), `COOKIE_SECURE=true`, `DEMO_MODE=false` and
   `ALLOWED_ORIGINS` to the public origin. The API refuses to start in production with the development secret
   or insecure cookies.
3. Point `DATABASE_URL`, `REDIS_URL` and the `S3_*` settings at the managed services. Keep credentials in the
   platform's secret store, not in the image.
4. Run `python -m app.cli migrate` once per release before starting new API and worker containers.
5. Run as many workers as needed. They coordinate through row locks, so adding workers needs no other change.
6. Build the backend image with `--build-arg WITH_OCR=true` if scanned documents need OCR.

The images run as a non-root user and include health checks. They have been written against the native
setup but have not been built on the development machine, which has no Docker.

## Health and logs

- `GET /api/healthz` returns 200 while the process is up (liveness).
- `GET /api/readyz` checks the database, storage and Redis and returns 503 if the database or storage is
  unreachable (readiness). Redis being down is reported but does not fail readiness.
- Logs are JSON lines on stdout with `request_id` (or job id in the worker), method, path, status and duration.
  Secrets are masked. Set `LOG_JSON=false` for readable local output.
- Each response carries `X-Request-ID`; error bodies include it, which makes support tickets traceable.
- Worker heartbeats are visible in Settings and at `GET /api/w/{slug}/jobs`.

## Graceful shutdown

The API is started with a 20-second graceful shutdown. The worker handles SIGTERM and SIGINT by finishing the
current stage, releasing the job without spending an attempt, and exiting. Give worker containers at least
30 seconds to stop (`stop_grace_period` in compose).

## Stuck or failed jobs

- A job whose worker died is requeued automatically once its lease expires (90 seconds by default). To do it
  immediately: `python -m app.cli reap`.
- Failed documents show the stage, attempt count and error in the inbox. Retrying from the UI or
  `POST /api/w/{slug}/documents/{id}/retry` gives the job a fresh attempt budget and keeps completed stages.
- `JOB_MAX_ATTEMPTS`, `JOB_LEASE_SECONDS` and `WORKER_HEARTBEAT_SECONDS` tune retry behaviour.

## Backups and restore

State lives in two places, and both need to be backed up together:

```bash
# Database (custom format, includes the vector extension's data)
pg_dump --format=custom --no-owner "$DATABASE_URL_PLAIN" > documind-$(date +%F).dump

# Object storage
aws s3 sync s3://documind ./documind-objects-$(date +%F)      # or: mc mirror local/documind ./backup
```

`DATABASE_URL_PLAIN` is the same URL without the `+psycopg` driver suffix. To restore:

```bash
createdb documind
psql documind -c "create extension if not exists vector"
pg_restore --no-owner --dbname=documind documind-2026-12-28.dump
aws s3 sync ./documind-objects-2026-12-28 s3://documind
```

Take the database dump first and the storage copy second. A page image without a database row is harmless; a
row pointing at a missing object shows up as a broken page. Restores have been tested only against the local
dev stack.

## Retention

Workspace admins set the retention period in Settings and can preview or run a purge there. The same is
available as `python -m app.cli purge` (dry run) and `python -m app.cli purge --apply`. Schedule the
command with cron or the platform's scheduler if purges should be automatic.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| Sign-in fails with `csrf_failed` or `bad_origin` | The browser origin is not in `ALLOWED_ORIGINS`, or cookies were set for a different host (`localhost` vs `127.0.0.1`) |
| Documents stay in "Queued" | No worker running, or the worker cannot reach the database; check its logs and `/api/readyz` |
| Scanned pages show "OCR unavailable" | Tesseract is not installed or `OCR_PROVIDER=none` |
| `devstack.py up` fails on Postgres | Port 54329 in use; set `DEVSTACK_PG_PORT` and update `DATABASE_URL` |
| Redis warnings in logs | Redis is optional; workers poll without it |
| `ALLOWED_ORIGINS` parse error at startup | Use a comma-separated list, not JSON |
| Search returns nothing for a new document | Indexing runs in the worker; the document must reach "Needs review" or "Ready" first |
