# Deploying BriefReady on Render

> **Deployment status (2026-12-26 final gap closure): BLOCKED — not executed.**
> `render.yaml` and this guide are prepared configuration only. No Render
> credentials, hosted PostgreSQL instance, AI provider keys or Docker daemon
> were available in the audit environment, so **no Render service was created,
> no container image was built, no hosted database migration was run and no
> public URL exists**. All local gates passed (see
> [`FINAL_RELEASE_READINESS_REPORT.md`](FINAL_RELEASE_READINESS_REPORT.md));
> local checks are listed in [Verification status](#verification-status).

BriefReady uses **one browser-visible origin** (`briefready-web`). The Next.js
server proxies `/api/*` to the private backend upstream via a server-only
`BACKEND_URL` (`frontend/app/api/[...path]/route.ts`), so session and CSRF
cookies are first-party and no cross-site cookie handoff is needed.

| Service | Directory | Runtime | Start command |
|---|---|---|---|
| `briefready-api` | `backend/` | Python 3.12 | `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1` |
| `briefready-web` | `frontend/` | Node 22 | `npx next start -p $PORT` |

The repository includes a `render.yaml` Blueprint, so Render can create both
services from the repo once credentials are available.

## 1. Prerequisites

- A Render account (https://render.com) and access to the repository. The
  project owner must push the repository to the Git remote first; this work
  stayed uncommitted locally.
- A PostgreSQL database. The intended provider is Supabase or Render
  PostgreSQL, for example:
  `postgresql+psycopg://postgres:<url-encoded-password>@db.<ref>.supabase.co:5432/postgres?sslmode=require`
  - URL-encode the password: `@` → `%40`, `#` → `%23`, `$` → `%24`.
  - Use the direct/session connection (port 5432) for migrations; a
    transaction-mode pooler (port 6543) may not support the migration path.
- Optional AI provider key(s) for OpenAI, xAI or Gemini. Without keys (or with
  `LLM_PROVIDER=none`) BriefReady runs the deterministic engine and reports
  that honest fallback.
- `BRIEFREADY_SECRET_KEY` generated with:
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
  Keep it stable across deploys: provider credentials stored in the database
  are encrypted with this key.

## 2. One-click blueprint (prepared, not executed)

1. Owner pushes the repository to GitHub. (No push or GitHub upload was made by
   the agent; base commit remains `67561413fe974485af6cd52391eceb09f98a4d36`.)
2. In Render: **New → Blueprint**, connect the repo, apply `render.yaml`.
3. Render asks for the `sync: false` values:
   - `DATABASE_URL` (backend) — the PostgreSQL URL above.
   - `CORS_ORIGINS` (backend) — `https://<your-frontend>.onrender.com` (exact
     scheme + host, no trailing slash). The browser only calls the frontend
     origin, so this is defence-in-depth for direct backend access.
   - `OPENAI_API_KEY` / `XAI_API_KEY` / `GEMINI_API_KEY` — optional.
   - `BRIEFREADY_SECRET_KEY` — the Fernet key generated above.
   - `BACKEND_URL` (**frontend**, server-only) —
     `https://<your-backend>.onrender.com`. Do **not** set
     `NEXT_PUBLIC_API_URL`; the browser bundle uses relative `/api`.
     If the backend URL is not known during the first Blueprint apply, apply
     once with a placeholder and update `BACKEND_URL` on `briefready-web`
     before testing.
4. The blueprint sets `SEED_DEMO_ACCOUNTS=false`, `COOKIE_SECURE=true`,
   `COOKIE_SAMESITE=lax`, `NLI_ENABLED=false`, `LLM_PROVIDER=none` and pins the
   backend to a single instance with `--workers 1`.
5. Deploy. The backend start command applies Alembic migrations
   (`alembic upgrade head`) before `uvicorn app.main:app` starts, and
   `init_db()` still runs its idempotent bootstrap on startup.
   - This expects a **fresh** database. A database previously created by
     `Base.metadata.create_all()` without an `alembic_version` table must be
     reconciled/stamped before `alembic upgrade head` can run; do not point
     this start command at such a database unmodified.

## 3. Manual setup (without the blueprint)

### Backend

- **New → Web Service**, language **Python**, root directory `backend`.
- Build: `pip install -r requirements.txt`
- Start: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- Instance count: **1** (do not scale workers/instances; see section 4).
- Health check path: `/api/health`
- Environment: `DATABASE_URL`, `CORS_ORIGINS`, `BRIEFREADY_SECRET_KEY`,
  optional provider keys, `PYTHON_VERSION=3.12.10`, `LLM_PROVIDER=none`,
  `NLI_ENABLED=false`, `SEED_DEMO_ACCOUNTS=false`, `COOKIE_SECURE=true`,
  `COOKIE_SAMESITE=lax`.

### Frontend

- **New → Web Service**, language **Node**, root directory `frontend`.
- Build: `npm install && npm run build`
- Start: `npx next start -p $PORT`
- Health check path: `/api/health` (proxied to the backend).
- Environment: `BACKEND_URL=https://<your-backend>.onrender.com` (server-only,
  read at request time by the `/api/*` proxy route). Leave
  `NEXT_PUBLIC_API_URL` unset/empty.

## 4. Points that matter

- **Same-origin topology removes the cross-origin CSRF blocker.** The browser
  only talks to the frontend origin; the Next.js route forwards `/api/*` to
  `BACKEND_URL`, including multiple `Set-Cookie` headers, SSE streaming,
  binary PDFs/ZIPs and error statuses. Cookies are host-only on the frontend
  origin, so `SameSite=lax` + `COOKIE_SECURE=true` under HTTPS works without a
  cross-site CSRF handoff. This topology is verified locally through the
  production Next.js server (`proxy_csrf_results.json`, `browser_e2e_results.json`)
  but **not yet against a public HTTPS Render URL**.
- **Single worker / single instance only.** Analysis idempotency locks,
  brief-save serialisation and rate limiters are process-local. `render.yaml`
  sets `--workers 1`; do not add workers or horizontal instances. Multi-worker
  or multi-instance scaling would need external coordination (for example
  PostgreSQL advisory locks or a shared lock service), which is not
  implemented or claimed. See
  [`SECURITY_AND_RETENTION.md`](SECURITY_AND_RETENTION.md).
- **Do not commit secrets.** They live only in Render's environment settings.
  `backend/.env`, `frontend/.env.local` and `backend/.briefready_secret_key`
  are git-ignored, and `backend/.dockerignore` / `frontend/.dockerignore`
  exclude them from Docker build contexts.
- **Never enable demo accounts in a hosted deployment.** `SEED_DEMO_ACCOUNTS`
  defaults to `true` for local/demo use and seeds five accounts with a
  published demo password; the blueprint explicitly sets it to `false`. There
  is no unauthenticated public judge/demo workspace in this release.
- **Migrations on PostgreSQL:** the Round 3 migration chain
  `eea9aefef66b → 7c1d9e4a2b6f → f4b2a9c7d1e3` was verified on fresh **local**
  real PostgreSQL 16.2 servers via `pgserver` (41 tables, `alembic check`
  clean, downgrade/re-upgrade, persistence across restart,
  `verify_postgres.py` `ok: true`). Hosted/cloud PostgreSQL
  (Supabase/Render) was **not** provisioned or migrated; re-run
  `alembic upgrade head` and the verification script on the hosted instance
  before production use. See
  [`POSTGRESQL_ALEMBIC_VERIFICATION.md`](POSTGRESQL_ALEMBIC_VERIFICATION.md)
  and the final report.
- **Filesystem is ephemeral** on Render unless you attach a disk. Generated
  projects, preview logs and ZIP exports are written under `GENERATED_PROJECTS_DIR`
  and `EXPORTS_DIR`; attach a Render disk (paid) at `/var/data` and point both
  variables under it (for example `/var/data/generated_projects` and
  `/var/data/exports`) to keep them.
- **Preview** spawns a Node process inside the backend service. The Render
  Python runtime does not install Node.js by default, so this is **unverified
  on Render**; it also competes with the web service's memory. Do not assume
  Studio preview works on the free plan.
- **Ollama is not available** on Render. Use OpenAI/xAI/Gemini keys or the
  deterministic engine. Local live verification used `qwen3.5:4b` through
  Ollama; paid cloud providers were not configured or called.
- **Free plan sleeps** after inactivity, which interrupts previews and builds.
  Starter plan or above is recommended for the Studio.
- **App Builder is template-only.** It generates and tests a small Node.js +
  static HTML template app (working item CRUD). On the final browser run
  (`BR-UI-20261225T191717Z`) requirement tests recorded 6 automated template
  tests passed / 0 failed and 5 manual `NOT_AUTOMATED` skipped of 11 cases
  (8 traceability rows). It is not arbitrary full-stack application generation.
- **CORS**: the backend keeps `CORS_ORIGINS` for direct-origin calls; the
  browser UI itself only calls the frontend origin. If direct cross-origin API
  calls are needed, `CORS_ORIGINS` must be exact (scheme + host, no trailing
  slash).

## 5. Known blockers / unverified items before calling this production-ready

1. **No public deployment exists.** No Render credentials, hosted database or
   public URL were available (`render whoami` failed with a Bad Gateway/network
   error; no service was created). Hosted HTTPS cookies/CSRF, hosted PostgreSQL
   migrations and the deployed browser workflow are **BLOCKED**.
2. **Hosted PostgreSQL migration/API verification.** Round 3 migrations were
   verified locally on fresh real PostgreSQL 16.2 servers (`pgserver`, head
   `f4b2a9c7d1e3`, 41 tables, API workflow `ok: true`, restart persistence),
   but no hosted Supabase/Render database was provisioned or migrated.
3. **`render.yaml` schema validation via Render API.** `render blueprints
   validate` was not executed successfully because no Render credentials/API
   access were available; only local YAML parsing was performed.
4. **Docker images / Compose stack.** `docker compose config` exits 0, but the
   Docker daemon is unavailable in this environment so no image was built and
   `docker compose up` was not run.
5. **Paid AI providers and NLI.** OpenAI/xAI/Gemini were not configured or
   called; `NLI_ENABLED=false` and no NLI model was exercised. Live local
   Ollama verified structured output, streaming and the full analysis →
   question → brief recomposition → edit → export path.
6. **Studio preview and ZIP/PDF export** under Render's Python runtime
   (Node availability, ephemeral disk, memory) are unverified.
7. **No public judge workflow.** Demo accounts are disabled in production and
   no separate judge/demo access path has been designed or approved.

## 6. Verification status

Executed locally during the final gap closure (2026-12-25/26 UTC):

- `docker compose config` — exit 0 after fixing the `volumes` indentation that
  previously made Compose reject `hf_cache` as a property of `pgdata`.
- `render.yaml` parsed with PyYAML; service names, `rootDir` paths, start
  commands (including `--workers 1`) and env keys checked.
- Backend full pytest gate (SQLite temp DB, opt-in live local Ollama full-path
  test and opt-in real local PostgreSQL test) — see
  [`FINAL_RELEASE_READINESS_REPORT.md`](FINAL_RELEASE_READINESS_REPORT.md) for
  the exact command, exit code and pass/skip counts.
- Fresh local real PostgreSQL 16.2 via `pgserver`: `alembic upgrade head` to
  `f4b2a9c7d1e3`, `alembic check` clean, metadata drift comparison,
  `evaluations/verify_postgres.py` API flow, `tests/test_master_phase6_postgres.py`,
  downgrade/re-upgrade in a separate disposable run and persistence across a
  server restart; see `POSTGRESQL_ALEMBIC_VERIFICATION.md`.
- Deterministic live API E2E (`python -m evaluations.run_e2e_spec_checks`) —
  fresh run `BR-E2E-20261225T191853Z`: 75/75 PASS, 1206/1206 assertions.
- Same-origin proxy/CSRF checks (`BR-PROXY-20261225T191716Z`, 11/11 PASS) and
  browser E2E through the production Next.js server (`BR-UI-20261225T191717Z`,
  26/26 PASS, 40 screenshots, clean isolated context) on desktop 1440×1000,
  tablet 768×1024 and mobile 390×844 / 360×800 — see the final report and
  `artifacts/e2e/traces/`.
- Frontend `npm run lint` and `npm run build` — exit 0; route `ƒ /api/[...path]`
  present.

Not executed (blocked):

- No `docker compose up --build` / `docker build` (Docker daemon unavailable).
- No Render Blueprint apply, no service creation, no public URL.
- No hosted PostgreSQL (Supabase/Render) connection or hosted migrations.
- No live browser verification of login/CORS/cookies over public HTTPS and no
  incognito hosted E2E.
- No AI provider calls on Render; no paid-provider live test.

## 7. After deploy (checklist for the operator)

1. Open `https://<frontend>.onrender.com/api/health` and confirm
   `{"status":"ok"}` (proxied to the backend through `BACKEND_URL`).
2. Open `https://<frontend>.onrender.com`, register a real account, and confirm
   in browser devtools that session + CSRF cookies are first-party, `HttpOnly`
   for the session cookie and `Secure` under HTTPS.
3. Confirm `GET https://<frontend>.onrender.com/api/auth/demo-accounts` shows no
   demo accounts with `SEED_DEMO_ACCOUNTS=false`.
4. Verify a create → analyze → answer question → brief recomposition → edit →
   approve → export workflow in a fresh incognito browser (this exercises the
   same-origin proxy, CSRF, cookies and export through one origin).
5. In **AI Providers**, test the configured provider and set routing if using a
   cloud provider; otherwise confirm the UI reports deterministic fallback.
6. Run Studio Plan → SRS (check semantic validation) → Prompts (check Group 4
   traceability) → App Builder plan/approve/build/tests/ZIP on the hosted URL.
7. Re-run `alembic current` / `alembic check` and `verify_postgres.py` against
   the hosted database before relying on persistence; attach a Render disk for
   generated projects/exports if Studio files must survive redeploys.
8. Record the deployed URL, service IDs, run timestamps and fresh evidence
   hashes in the release manifest; do not mark hosted deployment verified until
   these steps pass.
