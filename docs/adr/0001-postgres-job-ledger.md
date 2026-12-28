# 1. PostgreSQL as the job ledger, Redis as a wake-up signal

Status: accepted

## Context

Ingestion has several slow stages, and a worker can crash or be redeployed halfway through a document. The
UI needs to show which stage a document is in, how many attempts it has used and why it failed. Losing a job
or processing it twice would leave documents stuck or produce duplicate extraction runs.

Options considered: a Redis-backed task queue (RQ, Celery with Redis), a dedicated broker (RabbitMQ), or
keeping the queue in PostgreSQL next to the data.

## Decision

Jobs, stage attempts, leases and heartbeats are rows in PostgreSQL. Workers claim work with
`SELECT ... FOR UPDATE SKIP LOCKED`, hold a lease they refresh from a heartbeat thread, and record each stage
as it finishes. A reaper requeues jobs whose lease expired. Redis carries only a "work available" message so
idle workers wake up quickly; when Redis is unavailable they poll.

## Consequences

- Creating a document and its job happens in one transaction, so there is no window where a document exists
  without a job or the other way round.
- Job state can be joined with documents for the inbox query and inspected with plain SQL.
- A retried job resumes after the last completed stage instead of starting over.
- Throughput is bounded by PostgreSQL. For the expected volume (an operations team, not a firehose) that is far
  from a limit, and moving to a broker later only changes `app/domain/pipeline/jobs.py` and the worker loop.
- There is no scheduler beyond the reaper; retention purges and evaluation runs are triggered explicitly.
