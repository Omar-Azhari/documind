# 6. Server-side sessions with CSRF tokens

Status: accepted

## Context

The web app and API are served from the same origin through the Next.js proxy. Tokens stored in browser
storage are readable by any script that gets onto the page.

## Decision

- Login creates a random session token. Only its SHA-256 is stored. The token goes into an `HttpOnly`,
  `SameSite=Lax` cookie (`Secure` in production).
- A second, readable cookie holds a CSRF token. Every state-changing request must echo it in `X-CSRF-Token`,
  and the API also checks the `Origin` header against `ALLOWED_ORIGINS`.
- Passwords are hashed with Argon2id. Unknown emails are verified against a dummy hash so response timing does
  not reveal which accounts exist.
- Login, upload, search and ask have per-user or per-IP rate limits (Redis when available, otherwise in
  process).
- Permissions are checked in the API for every route. The frontend mirrors the permission map only to disable
  controls and explain why.

## Consequences

- Sessions can be revoked server-side (logout, expiry) and none of the credentials are readable by scripts.
- Requires a database lookup per request; sessions are indexed by token hash.
- A separate API client (CLI, integration) would need an API-key scheme, which is not implemented.
