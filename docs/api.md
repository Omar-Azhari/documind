# API

The API is documented by FastAPI's OpenAPI schema: browse it at http://localhost:8010/api/docs or read
[api/openapi.json](api/openapi.json). The frontend's types in `frontend/src/lib/api-schema.ts` are generated
from that file (`npm run gen:api`).

## Conventions

- All workspace routes live under `/api/w/{slug}/`. A user who is not a member of the workspace gets 404.
- Authentication is a session cookie (`dm_session`). State-changing requests also need the CSRF token from the
  `dm_csrf` cookie in an `X-CSRF-Token` header and an `Origin` header that is in `ALLOWED_ORIGINS`.
- Errors always look like this, with a stable `code`:

  ```json
  {"error": {"code": "stale_revision", "message": "Someone else changed this field...", "details": {}, "request_id": "9f2c..."}}
  ```

  Common codes: `validation_error` (422), `permission_denied` (403), `csrf_failed` (403), `not_found` (404),
  `stale_revision` (409), `approval_blocked` (409), `rate_limited` (429), `payload_too_large` (413). Rejected
  uploads are reported per file with codes such as `unsupported_type`, `content_mismatch`, `pdf_encrypted`,
  `pdf_truncated`, `too_large` and `empty_file`.
- Lists take `page` and `page_size` and return `{items, total, page, page_size}`.
- Money is `{"amount": "20052.44", "minor": 2005244, "currency": "GBP"}`. Timestamps are ISO 8601 in UTC.
- Writes that change a document or field take `expected_revision`; a mismatch returns 409.

## Example session

The examples call the API directly on port 8010 with a cookie jar. Through the web app, use port 3100 and the
same paths.

```bash
API=http://localhost:8010
ORIGIN=http://localhost:3100
WS=kestrel-ops

# Sign in. The response sets dm_session and dm_csrf.
curl -s -c jar -H "Origin: $ORIGIN" -H "Content-Type: application/json" \
  -d '{"email":"riley.reviewer@documind.test","password":"demo-review-2026"}' \
  $API/api/auth/login
CSRF=$(awk '$6=="dm_csrf"{print $7}' jar)

# Upload two files
curl -s -b jar -H "Origin: $ORIGIN" -H "X-CSRF-Token: $CSRF" \
  -F files=@fixtures/golden/invoice-tamarack-TFS-2219-3pages.pdf \
  -F files=@fixtures/golden/purchase-order-PO-2026-0418.pdf \
  -F duplicate_policy=skip \
  $API/api/w/$WS/documents

# Documents that need review, newest first
curl -s -b jar "$API/api/w/$WS/documents?status=needs_review&sort=created&order=desc&page_size=20"

# One document with its fields, issues, evidence and pipeline state
curl -s -b jar $API/api/w/$WS/documents/$DOC_ID
```

Correcting a field and approving the document:

```bash
curl -s -b jar -X PATCH -H "Origin: $ORIGIN" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"action":"correct","value":{"amount":"20052.44","currency":"GBP"},"reason":"Stated total is transposed","expected_revision":1}' \
  $API/api/w/$WS/documents/$DOC_ID/fields/$FIELD_ID

curl -s -b jar -H "Origin: $ORIGIN" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"expected_revision":4}' \
  $API/api/w/$WS/documents/$DOC_ID/approve
```

`action` is one of `accept`, `correct`, `reject` or `reset`. If anything still blocks approval the response is
`409 approval_blocked` with the list of blockers; `GET .../approval-check` returns the same list without
trying.

Search, ask and export:

```bash
curl -s -b jar "$API/api/w/$WS/search?q=ergonomic+task+chair&mode=hybrid"

curl -s -b jar -H "Origin: $ORIGIN" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"question":"How many ergonomic task chairs were ordered?"}' \
  $API/api/w/$WS/ask
# -> {"status":"answered","text":"...","citations":[{"document_id":"...","page":1,...}],...}
#    or {"status":"insufficient_evidence","citations":[],"retrieval":{"reason":"no_overlap",...},...}

curl -s -b jar -H "Origin: $ORIGIN" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -H "Idempotency-Key: export-2026-12-28-1" \
  -d '{"format":"csv"}' \
  $API/api/w/$WS/exports
```

Repeating an export with the same `Idempotency-Key` and body returns the original export; the same key with a
different body is rejected with `422 idempotency_mismatch`. Only approved documents are included.

## Roles

| Permission | Viewer | Reviewer | Admin |
| --- | :---: | :---: | :---: |
| Read documents, search, ask, read templates and evaluations | yes | yes | yes |
| Upload, review, approve, assign, comment, reprocess, export, read audit log | | yes | yes |
| Delete documents, edit templates, run evaluations, change settings, manage members, purge | | | yes |
