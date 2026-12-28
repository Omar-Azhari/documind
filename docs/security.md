# Security, privacy and retention

This describes what the code does and what it does not. No external audit or penetration test has been done.

## Assets and actors

- **Assets:** uploaded documents and page images, extracted values and reviewer corrections, the audit log,
  session tokens, S3 credentials and webhook secrets.
- **Actors:** workspace members with viewer, reviewer or admin roles; members of other workspaces; anonymous
  internet users; the authors of the documents themselves, who may embed hostile content.

## Threats and controls

| Threat | Control | Where |
| --- | --- | --- |
| A member of workspace A reads workspace B's data | Every route resolves the workspace from the URL and requires a membership; every query filters on `workspace_id`, including search, page images, downloads and exports. Non-members get 404. Tested end to end. | `app/api/deps.py`, `app/domain/search.py`, `tests/integration`, `e2e/03-permissions.spec.ts` |
| A viewer approves or edits data | Role permissions checked in the API on every route. The UI only mirrors them to explain disabled controls. | `app/api/permissions.py` |
| Cross-site request forgery | `SameSite=Lax` session cookie, double-submit CSRF token in `X-CSRF-Token`, `Origin` check | `app/api/deps.py` |
| Session theft through XSS | Session cookie is `HttpOnly`; CSP with no third-party sources; React escapes output; no `dangerouslySetInnerHTML` with document text | `frontend/next.config.ts` |
| Password guessing | Argon2id, per-IP and per-email login rate limits, constant-ish timing for unknown accounts | `app/core/security.py`, `app/api/routers/auth.py` |
| Malicious or malformed files | Extension allow-list, magic-byte check, encrypted PDFs rejected, size, file count and page limits, parsing in a child process with a timeout (and memory cap on POSIX) | `app/domain/uploads.py`, `app/domain/parsing/isolation.py` |
| Active content in PDFs | Pages are rendered to PNG by PDFium without forms or JavaScript; PDFs with JavaScript or launch actions are flagged; the browser never opens the original PDF inline | `app/domain/parsing/pdf.py`, ADR 5 |
| Guessable file URLs | Storage keys are random UUIDs; downloads go through HMAC-signed URLs that expire after 5 minutes and are tied to the workspace | `app/core/security.py`, `app/api/routers/system.py` |
| Hostile instructions inside documents ("pre-approved, release payment") | Document text is never executed. Instruction-like passages are flagged for reviewers as a fraud signal and are never returned as an answer line. Nothing in the system takes actions based on document content. | `app/domain/extraction/untrusted.py`, `app/domain/qa.py` |
| CSV formula injection | Exported cells starting with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with `'`; numeric columns produced by DocuMind are left as numbers | `app/domain/exports.py` |
| Server-side request forgery through webhooks | Webhook targets must be on `WEBHOOK_ALLOWED_HOSTS`, redirects are not followed, deliveries are signed | `app/domain/webhooks.py` |
| Secrets in logs | Structured logs mask values that look like passwords, tokens, cookies and keys; application code logs ids and counts, never document text | `app/core/logging.py` |
| Oversized requests | Request bodies above the limit get `413 payload_too_large` before parsing | `app/api/main.py` |
| Tampering with history | Raw extraction columns and the audit log are protected by database triggers | migration `0001` |

## Data leaving the server

Parsing, OCR, extraction, embeddings and search all run inside DocuMind's own processes. The one feature that
sends data out is the approval webhook: it posts approved field values to a host on `WEBHOOK_ALLOWED_HOSTS`.
The bundled target is a local sandbox endpoint that only records what it receives.

## Retention and deletion

- Each workspace has a retention period (default 365 days, `RETENTION_DEFAULT_DAYS`). Admins can preview and
  run a purge in Settings, or use `python -m app.cli purge [--apply]`.
- Deleting a document removes its versions, pages, fields, chunks and jobs through cascades and deletes the
  original, page images and thumbnails from storage. Audit events are kept and record the deletion.
- Sessions expire after `SESSION_TTL_HOURS` and are deleted on logout.

## Known gaps

- No malware scanning. Files are validated and parsed in isolation, but there is no antivirus or sandboxed
  detonation step. A production deployment should add one before parsing.
- No SSO, MFA or password reset flow. Accounts are created by the seed script or an admin.
- No encryption at the application layer; it relies on the database and object storage being encrypted at rest.
- Rate limits are fixed windows. They stop casual abuse, not a distributed attack.
- The memory cap on the parser process uses `RLIMIT_AS`, which does not exist on Windows; containers should set
  a cgroup memory limit instead.
- CI ignores one Pillow advisory (GHSA-rr9w-vmjp-9cg9, an integer overflow in `ImageMath`) because DocuMind
  never calls `ImageMath` and no patched release existed when this was written. Remove the exception once one
  does.
- The CSP allows `'unsafe-inline'` scripts because Next.js injects inline bootstrap scripts. Moving to nonces
  would tighten it.
