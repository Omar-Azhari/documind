# Status

What is implemented and how each part has been checked. "Automated" means a test in this repository covers
it; "manual" means it was checked by hand in the browser; "not exercised" means the code exists but has not
been run end to end.

## Core

| Capability | State | How it was checked |
| --- | --- | --- |
| Sign-in, sessions, CSRF, roles, workspaces | done | automated: `test_unauthenticated_and_csrf`, `test_role_permissions`, `e2e/03-permissions` |
| Tenant isolation in queries, search, page images, downloads | done | automated: `test_cross_tenant_isolation`, `e2e/03-permissions` |
| Upload validation (limits, type sniffing, encrypted and corrupt PDFs), random storage keys | done | automated: `test_invalid_files_are_rejected_with_reasons`, `test_upload_sniffing_rejects_with_stable_codes`, `e2e/02-failure` |
| Duplicate detection and new versions | done | automated: `test_duplicate_upload_and_new_version`, `e2e/02-failure` |
| Durable pipeline: leases, heartbeats, retries with backoff, reaper, resume after last stage | done | automated: `test_transient_failure_retries_and_permanent_failure_resumes`, `test_lost_worker_lease_is_reaped` |
| Extraction with evidence; money, currency and date rules; sum checks; missing fields | done | automated: `tests/unit/test_extraction.py`, `test_money_dates.py`, `test_golden_flow` |
| Review: accept, correct with reason, reject, approve, history, audit | done | automated: `test_golden_flow`, `e2e/01-golden` |
| Optimistic concurrency on fields and documents | done | automated: `test_stale_review_is_rejected`, `e2e/02-failure` |
| Export of approved data as CSV and JSON, formula escaping, idempotency keys | done | automated: `test_only_approved_documents_are_exported`, `test_export_neutralises_formula_injection`, `test_golden_flow`, `e2e/01-golden` |
| Search: lexical, vector, hybrid, filters, highlighted passages, page deep links | done | automated: `e2e/01-golden`, evaluation retrieval metrics |
| Questions: extractive answers, abstention, citation validation | done | automated: `test_answer_abstains_and_ignores_instructions`, `test_golden_flow`, `e2e/01-golden`, evaluation QA and citation metrics |
| Documents with embedded instructions treated as data | done | automated: `test_instruction_like_content_is_treated_as_data`, `e2e/02-failure` |
| Evaluation harness with stored runs, UI drill-down and CLI | done | automated: `e2e/04-evaluation`; CLI runs give identical results on repeat |
| Deletion removes storage objects and index entries | done | automated: `test_deletion_removes_storage_and_index` |
| Log redaction, signed links, rate limits, body size limit | done | automated: `test_log_redaction`, `test_password_hashing_and_signed_links`, `test_rate_limiter_blocks_after_limit`, `test_body_size_limit` |
| UI: inbox, documents, workstation, review queue, search, templates, evaluations, settings, exports | done | automated flows above plus screenshots at 1440, 1280, 1024 and 390 px wide, reviewed by hand |

## Extended

| Capability | State | How it was checked |
| --- | --- | --- |
| Assignment, priority and comments | done | automated: `test_assignment_comments_reprocess_and_webhook` |
| Template versions with validation and example output | done | automated (publish and reprocess) plus manual check of the editor |
| Reprocessing with a new template version | done | automated: `test_assignment_comments_reprocess_and_webhook` |
| Comparing extraction runs | API only | the runs endpoints are tested; there is no comparison screen yet |
| Approval webhook to the local accounting sandbox, signed | done | automated: same test, plus `test_webhook_signatures` |
| Retention settings and purge | done | dry run checked by hand; the purge calls the same `delete_document` covered by `test_deletion_removes_storage_and_index` |
| S3 storage adapter | done | automated against a stubbed client (`test_s3_storage.py`); not run against a live MinIO |

## Not exercised or not built

| Item | Notes |
| --- | --- |
| OCR | Adapter for Tesseract exists. Tesseract was not installed on the development machine, so scanned pages are routed to review with "OCR unavailable". |
| Docker images and compose | Written, not built or run (no Docker on the development machine). |
| CI workflow | Runs on GitHub Actions; see the badge or the Actions tab for its latest result. |
| SSO, MFA, password reset | Not built. |
| Malware scanning | Not built. Files are validated and parsed in an isolated process only. |
| Dark theme | Not offered; one light theme by design. |
