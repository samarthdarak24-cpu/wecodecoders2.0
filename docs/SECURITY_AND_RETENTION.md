# Security, Session Lifetime and Retention Notes

This document records the security controls that exist in BriefReady today and the
retention/deletion gaps that remain. It is an engineering description of the
implemented behaviour, not a legal compliance certification or a promise of a
particular retention period.

## Authentication and sessions

- Passwords are stored as salted `scrypt` hashes (PBKDF2-SHA256 fallback when
  `scrypt` is unavailable). Plaintext passwords are never stored or written to
  application logs.
- Sessions are server-managed rows in `user_sessions`. Only a SHA-256 digest of
  the random session token is persisted; the raw token exists only in the
  client's `HttpOnly` cookie. The separate CSRF token is stored with the session
  and sent in a non-`HttpOnly` cookie plus the `X-CSRF-Token` header.
- Session lifetime defaults to **12 hours**. `SESSION_TTL_HOURS` (float
  hours, `0 < value <= 720`) sets the normal lifetime. `SESSION_TTL_SECONDS`
  (integer seconds, `1..2592000`) is an optional override that takes precedence
  when set. Both values validate at startup. The same effective lifetime is
  used for the session `expires_at` timestamp and the cookie `Max-Age`.
  `GET /api/auth/me` exposes the session `created_at`, `expires_at` and
  `last_seen_at` metadata.
- Expired, revoked, malformed and unknown session tokens are rejected with
  `401`. Cookie-authenticated state-changing requests (`POST`/`PATCH`/`PUT`/
  `DELETE`) require a matching `X-CSRF-Token`; missing or wrong tokens return
  `403`. Logout revokes the session row.
- Cookie security flags are controlled by `COOKIE_SECURE` and
  `COOKIE_SAMESITE` (`lax` by default). The supported topology is same-origin:
  the browser calls relative `/api/*` on the Next.js server, which proxies to
  the private backend upstream, so session and CSRF cookies are first-party and
  do not need `SameSite=None`. HTTPS deployments set `COOKIE_SECURE=true`.

## Rate limits

- `ANALYSIS_RATE_LIMIT_PER_MINUTE` (default `100`, validated `1..100000`) caps
  `POST /api/analyze` requests per client IP in an in-memory one-minute window;
  excess requests receive `429`.
- `LOGIN_MAX_ATTEMPTS_PER_MINUTE` (default `20`) limits repeated login attempts
  per IP/email pair and returns `429` after the threshold.
- `POST /api/ai/providers/{provider}/test` has a short per-provider in-process
  cooldown (1 second, started when the provider call finishes) and returns
  `429` while cooling down.
- These counters are process-local (not shared across multiple workers) and
  reset on restart. They are not a substitute for an edge/WAF rate limiter in a
  multi-instance deployment.

## Concurrency and single-worker topology

- Every supported launch config runs **one API worker** (`--workers 1` in
  `render.yaml` and `backend/docker-entrypoint.sh`; `WEB_CONCURRENCY=1` in
  `backend/Dockerfile`; the same expectation is documented in
  `docker-compose.yml`). All supported launch configs assume a single API
  instance.
- Analysis idempotency locks (one analysis per request for concurrent
  `POST /api/requests/{id}/analyze` calls) and brief-save serialisation
  (append-only version numbering) are Python in-process locks. Like the rate
  limiters, they are **process-local and not shared across multiple workers,
  processes or instances**. Multi-worker or multi-instance scaling is
  **unsupported**; it would need external coordination (for example PostgreSQL
  advisory locks or a shared lock service) which is not implemented or claimed.
- Brief saves are optimistic: a client that sends `base_version` gets `409`
  when a newer version already exists, identical content does not create a new
  version, and approved brief versions stay immutable.
- Covered by `backend/tests/test_brief_versions.py` (including two simultaneous
  editors) and `backend/tests/test_master_phase4_security.py` (concurrent
  analysis requests, launch-config assertions and rollback fault injection).

## Secrets and logs

- Provider API keys submitted through the Studio credential endpoint are
  encrypted at rest with the application secret store (`SECRET_KEY_FILE`, or
  `BRIEFREADY_SECRET_KEY` when supplied by the environment). Only a masked last-four
  suffix is returned by the API. Keys can be deleted through
  `DELETE /api/ai/providers/{provider}/credentials`.
- Provider credentials may alternatively come from environment variables
  (`OPENAI_API_KEY`, `XAI_API_KEY`, `GEMINI_API_KEY`, `LLM_API_KEY`). Real keys,
  session cookies and passwords must not be placed in source control, logs,
  exports or evidence files.
- Error responses and provider test results are structured and do not echo
  credentials. Request bodies and auth headers are not logged by the harnesses
  or the application.

## Storage, deletion and retention

- Primary application data lives in the configured SQL database
  (`DATABASE_URL`), with generated previews/exports under
  `GENERATED_PROJECTS_DIR` and `EXPORTS_DIR`.
- `DELETE /api/requests/{request_id}` deletes the request through SQLAlchemy's
  cascading relationships. Related segments, requirements, analyses, findings,
  questions, dependencies, briefs, comments, feedback, proposed changes,
  usage records and legacy audit rows are removed with it. The action itself is
  recorded as a `request_deleted` event.
- **Retention gaps (implemented behaviour, intentionally documented rather
  than hidden):**
  - There is no self-service account deletion or whole-workspace purge
    endpoint. Removing a member removes the membership and project overrides
    but does not erase authored comments, audit events or historical versions.
  - Immutable `source_messages`, workspace-level `audit_events`, `projects`,
    `scope_change_sets`/`scope_change_items`/decisions, `user_sessions`
    (expired/revoked rows), `workspace_invitations` and `usage_records` linked
    by nullable request IDs are not all removed by request deletion. In
    particular, source messages and audit events can remain after the request
    row is gone and require an operator-approved purge if full erasure is
    required.
  - There is no scheduled TTL cleanup job that physically deletes expired
    sessions, expired invitations or old generated exports. Expiry is enforced
    at access time; rows and files remain on disk until an operator removes
    them.
  - Export ZIP/PDF files written to the configured export directory are not
    automatically garbage-collected.
  - Database backups and provider-side logs are outside the application and
    need an operator-defined retention schedule.
- Operators handling sensitive client data should define their own retention
  period, run periodic cleanup/purge procedures for the tables/files above and
  remove generated exports and database backups when no longer needed.

## Transaction and failure behaviour

- Request creation commits request, initial source message and audit records in
  one database transaction. If the transaction fails before commit (verified by
  a SQLAlchemy `before_commit` fault-injection test), all writes for that
  request roll back and leave no partial rows; the session remains usable for
  subsequent requests.
- Provider calls have explicit timeouts, bounded retries for transient errors
  (429/5xx/network), no retries for 401/403, and structured failures for
  malformed output. Streaming is bounded by read timeout and total duration;
  partial streams are not reported as complete success.
- Deterministic analysis remains the default public-demo mode
  (`LLM_PROVIDER=none`); provider tests are explicit endpoint calls and do not
  silently change analysis provenance.

## Verification references

- `backend/tests/test_master_phase4_security.py` covers TTL validation,
  injectable-clock expiry boundaries, CSRF, revoked/forged sessions, analysis
  burst configuration, and true database rollback fault injection.
- `backend/tests/test_master_phase3_provider.py` covers provider timeout,
  retry/backoff bounds, auth non-retry, malformed output and bounded streaming;
  the live local Ollama structured+stream probe is gated by
  `BRIEFREADY_TEST_OLLAMA=1`.
- `backend/evaluations/e2e_harness/security_checks.py` exercises WS-010
  (including a short-TTL isolated server for real wall-clock expiry), J3
  (including an isolated low-limit analysis burst server and a built frontend
  bundle secret scan) and J4 (latency, concurrency and live provider probes).
