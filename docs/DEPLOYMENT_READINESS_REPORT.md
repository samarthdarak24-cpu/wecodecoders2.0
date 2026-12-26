# Deployment readiness report

Date: 2026-12-26 (final gap-closure pass; latest executed evidence is 2026-12-25 UTC).
Scope: local release readiness for self-hosted deployment; hosted deployment was not executed.

> **Status: BLOCKED for hosted public deployment; READY WITH DOCUMENTED
> LIMITATIONS for local/self-hosted evaluation.**
>
> No Render credentials or hosted database were available (`render whoami` exit 1:
> `Bad Gateway`), no public URL exists, and the Docker daemon is unavailable
> (`docker info` exit 1). `render.yaml` and `docker-compose.yml` are prepared,
> syntax-checked configuration only. All fresh local gates passed or are
> explicitly reported as blocked/unverified below. Full commands, run IDs,
> artifact hashes and separate test categories are in
> [`FINAL_RELEASE_READINESS_REPORT.md`](FINAL_RELEASE_READINESS_REPORT.md) and
> `artifacts/e2e/traces/round3_final_evidence_manifest.json`.

## Readiness status

| Area | Status | Evidence (fresh 2026-12-25/26 UTC final pass) |
|---|---|---|
| Same-origin browser/API topology | Ready, verified locally | Next.js `frontend/app/api/[...path]/route.ts` proxies `/api/*` to server-only `BACKEND_URL`; `NEXT_PUBLIC_API_URL` default empty. Local HTTP production-server proxy/CSRF suite 11/11 PASS (`BR-PROXY-20261225T191716Z`). Public HTTPS behavior **BLOCKED**. |
| Cookie auth + CSRF | Verified locally | Double-submit `briefready_csrf` cookie retained; session cookie HttpOnly; proxy forwards multiple `Set-Cookie` headers; missing/wrong/stale CSRF rejected 403; forged/revoked cookies 401. |
| Frontend typecheck/build | Pass | `npm run lint` exit 0, `npm run build` exit 0; route `ƒ /api/[...path]` present. Bundle secret scan 0 hits. |
| Backend automated regression | Pass | `258 passed, 0 failed, 0 skipped (1 warning) in 356.72s (0:05:56)` — full gate with `BRIEFREADY_TEST_OLLAMA=1` and fresh local `BRIEFREADY_TEST_POSTGRES_URL`; 0 failed, 0 skipped. Includes new SRS/snapshot-exclusion regression tests. |
| Deterministic live API E2E | Pass | `python -m evaluations.run_e2e_spec_checks`: 75/75 PASS, 1206/1206 assertions, run `BR-E2E-20261225T191853Z`. |
| Browser E2E (clean context) | Pass locally | `BR-UI-20261225T191717Z`: 26/26 PASS, 40 screenshots, viewports 1440×1000, 768×1024, 390×844, 360×800; 0 page errors, 0 failed requests, 1 expected signed-out `/api/auth/me` 401 console message. Public incognito HTTPS E2E **BLOCKED**. |
| PostgreSQL 16.2 local server | Verified locally | Fresh throwaway local PostgreSQL 16.2 (`pgserver`): Alembic upgrade `eea9aefef66b → 7c1d9e4a2b6f → f4b2a9c7d1e3`, `alembic check` clean, downgrade base and re-upgrade in a separate database, metadata drift comparison 0 missing tables/columns/indexes (41 tables including `alembic_version`), `evaluations/verify_postgres.py` `ok: true`, opt-in PostgreSQL pytest passed, full gate passed, data persisted across server stop/restart with identical counts. Hosted PostgreSQL **BLOCKED**. |
| PostgreSQL schema head | Verified locally | Alembic head `f4b2a9c7d1e3`; 40 ORM tables + `alembic_version`; workspace indexes present; `alembic check` → no new upgrade operations. |
| Docker Compose configuration | Parses | `docker compose config` exit 0 after fixing the `volumes` indentation bug (`hf_cache` was nested under `pgdata`). |
| Docker image build / Compose up | **BLOCKED** | Docker daemon unavailable (`docker info` exit 1: pipe missing). No image was built, no container started, no containerized PostgreSQL or entrypoint run. |
| Render Blueprint / hosted services | **BLOCKED** | `render.yaml` parsed locally (two services, root dirs, start commands, env keys, single worker); `render whoami` exit 1 (`Bad Gateway`); no Blueprint apply, no hosted DB, no public URL. |
| Single-worker topology | Enforced in launch configs | `render.yaml` `--workers 1`; `backend/docker-entrypoint.sh` runs `alembic upgrade head` then `uvicorn ... --workers 1`; `backend/Dockerfile` sets `WEB_CONCURRENCY=1`; Compose runs the entrypoint. Locks/rate limiters are process-local; multi-worker/multi-instance scaling is unsupported and not claimed. |
| Live LLM provider | Local Ollama only | Fresh full-gate opt-in live tests passed against local Ollama `qwen3.5:4b` (structured output + stream + full analysis→question→brief recomposition→edit→export workflow). OpenAI/xAI/Gemini were not configured or called. NLI model not verified (`NLI_ENABLED=false`). |
| Evaluation evidence | Mixed / negative on v2 | v1 strict extraction F1 0.9655; new synthetic held-out v2 (authored after rule freeze) strict extraction F1 0.4173, actor F1 0.2500, missing-decision F1 0.0513, scope classification F1 0.4138. Weak v2 generalization is reported as negative evidence, not tuned away; synthetic ≠ real-world validation. |
| SRS / Prompt / App Builder truthfulness | Mitigated and tested | SRS semantic validation 14/14 in browser run (8 FRs, 51 TBDs); exclusion snapshot bug found by browser gate was fixed (snapshot now preserves `exclusion`, SRS recognizes out-of-scope prefixes); Group 4 carries all FR IDs/source IDs/evidence quotes; App Builder UI/subtitle says small tested Node.js + static HTML template app, not arbitrary production software; manual requirement tests stay `NOT_AUTOMATED`. |

## Architecture / topology

- **Browser-visible origin:** Next.js frontend (local `http://localhost:3000`; planned Render `briefready-web`).
- **Proxy:** `frontend/app/api/[...path]/route.ts` forwards `/api/*` to the upstream read from server-only `BACKEND_URL` (local default `http://127.0.0.1:8000`; Render `https://<backend>.onrender.com`). The browser bundle uses relative `/api/*`; `NEXT_PUBLIC_API_URL` stays empty so the backend origin is never inlined into `NEXT_PUBLIC_*`.
- **Backend:** FastAPI (`briefready-api` planned Render service), single instance/worker. SQLite is the local default; PostgreSQL 16 is the Compose and Render target.
- **Cookies/CSRF:** the double-submit `briefready_csrf` cookie is readable by frontend JavaScript on the same origin; under HTTPS set `COOKIE_SECURE=true` and `COOKIE_SAMESITE=lax`. No cross-site cookie handoff is required by the supported topology.
- **CORS:** `CORS_ORIGINS` remains an exact allowlist for direct-origin backend calls / defence in depth; the browser UI calls the frontend origin only.

## What changed in this final pass (deployment-relevant)

1. **Same-origin proxy** added and wired through `frontend/lib/api.ts`, `frontend/lib/studio-api.ts`, Workspace/Studio calls, env examples, `render.yaml`, `docker-compose.yml`, `frontend/Dockerfile`. Removed the outdated “build-time `NEXT_PUBLIC_API_URL` must point at public backend” requirement.
2. **Single-worker enforcement/documentation** in render/entrypoint/Dockerfile/Compose and `docs/SECURITY_AND_RETENTION.md`; concurrency tests for brief saves and parallel analyze added.
3. **`docker-compose.yml` volume bug fixed** so `hf_cache` is a top-level volume instead of an invalid property of `pgdata`; `docker compose config` now exits 0.
4. **SRS/Prompt/Builder truthfulness fixes:** semantic SRS validation, traceability prompt grouping, snapshot exclusion preservation, template-only App Builder copy.
5. **Provider fallback metadata and failure coverage** plus live local Ollama full-path test; deterministic fallback is disclosed in UI (`UI-META-01`).
6. **Eval arithmetic fix and v2 synthetic held-out evaluation** with honest weak results.
7. **No commit, push, PR or GitHub upload.** Base `HEAD` remains `67561413fe974485af6cd52391eceb09f98a4d36` on `main`; everything is in the working tree.

## Required owner steps before a hosted release (BLOCKED items)

1. **Push the repository** to the Git remote yourself if deploying via Render Blueprint (the agent was instructed not to commit/push/upload). Confirm base and new files are included; never commit `.env`, `.env.local`, `.briefready_secret_key`, `*.db` or generated exports.
2. **Provision PostgreSQL** (Render PostgreSQL or Supabase, direct/session connection port 5432 for migrations). Run from a machine with DB access:
   - `DATABASE_URL=<postgresql+psycopg URL> python -m alembic upgrade head`
   - `DATABASE_URL=<...> python -m alembic current` → `f4b2a9c7d1e3 (head)`
   - `DATABASE_URL=<...> python -m alembic check` → `No new upgrade operations detected.`
   - `DATABASE_URL=<...> python evaluations/verify_postgres.py` → `"ok": true`
   - Confirm persistence across a restart/redeploy. This is the hosted equivalent of the fresh local PostgreSQL checks; it has not been executed against a hosted DB.
3. **Apply Render Blueprint** (`render.yaml`) or create two web services manually:
   - Backend root `backend`, Python 3.12, start `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`, instance count 1, health `/api/health`.
   - Frontend root `frontend`, Node 22, build `npm install && npm run build`, start `npx next start -p $PORT`, env **`BACKEND_URL=https://<backend>.onrender.com`** (server-only), leave `NEXT_PUBLIC_API_URL` empty/unset.
   - Backend env: `DATABASE_URL`, `CORS_ORIGINS=https://<frontend>.onrender.com`, `BRIEFREADY_SECRET_KEY` (stable Fernet key), `LLM_PROVIDER=none` (or configured provider), `NLI_ENABLED=false`, `SEED_DEMO_ACCOUNTS=false`, `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`, provider keys only if intentionally using a paid provider.
   - Do **not** scale workers or instances; locks/rate limiters are process-local.
4. **Verify public HTTPS workflow in a fresh incognito browser** after deploy:
   - `https://<frontend>.onrender.com/api/health` → `{"status":"ok"}` via proxy.
   - Register/login; devtools confirms session/CSRF cookies are first-party, session HttpOnly, `Secure` under HTTPS; `/api/auth/demo-accounts` returns no demo accounts with `SEED_DEMO_ACCOUNTS=false`.
   - Create → analyze → answer → brief edit/approve → export MD/TXT → Studio Plan → SRS validation (14/14) → Prompts (Group 4 traceability) → App Builder plan/approve/build/tests/ZIP. Verify no unexpected CORS/cookie/CSRF errors.
   - If using a cloud provider: test connection/structured/stream in AI Providers; otherwise confirm deterministic fallback reason is displayed. Paid providers were not live-tested locally.
   - Re-run `alembic current/check` and `verify_postgres.py` against hosted DB; attach a Render disk if generated projects/exports must survive redeploys. Studio preview depends on Node availability inside the Python service and is unverified on Render.
5. **Resolve the public judge/demo workflow decision.** This release intentionally has no unauthenticated public demo workspace and no predictable credentials; production disables demo seeding. Any public judge access needs an explicit, safe design.
6. **Docker/Compose path (optional):** on a host with Docker daemon, run `docker compose up --build`, check `db`, `backend` and `frontend` healthchecks, register/login through `http://localhost:3000`, and run `node frontend/scripts/proxy_csrf_tests.mjs` / `node frontend/scripts/e2e_browser_verification.mjs` against the stack. Not executed here.

## Commands verified in this environment (fresh final pass)

```powershell
# Backend full gate: local PostgreSQL 16.2 + live local Ollama + SQLite tests
python -u "$env:TEMP\opencode\pg_final_gap_driver.py"
# -> exit 0; 258 passed, 0 failed, 0 skipped (1 warning) in 356.72s (0:05:56)

# Deterministic live API E2E
cd backend
python -m evaluations.run_e2e_spec_checks
# -> exit 0; 75/75 PASS, 1206/1206 assertions, BR-E2E-20261225T191853Z

# Local proxy/CSRF and browser E2E through next start (backend 8000 / frontend 3000)
cd frontend
node scripts/proxy_csrf_tests.mjs          # exit 0; 11/11 PASS, BR-PROXY-20261225T191716Z
node scripts/e2e_browser_verification.mjs  # exit 0; 26/26 PASS, 40 screenshots, BR-UI-20261225T191717Z

# Evaluations
cd backend
python -m evaluations.run_round3_eval --output evaluations/results/round3_eval_results.json
python -m evaluations.render_round3_report --output ..\docs\ROUND3_EVAL_REPORT.md
python -m evaluations.run_round3_eval --dataset evaluations/datasets/round3_heldout_v2_synthetic.json --output evaluations/results/round3_eval_results_heldout_v2.json
python -m evaluations.render_round3_report --results evaluations/results/round3_eval_results_heldout_v2.json --dataset evaluations/datasets/round3_heldout_v2_synthetic.json --output ..\docs\ROUND3_HELDOUT_V2_EVAL_REPORT.md

# Frontend and config checks
cd frontend && npm run lint && npm run build   # exit 0 / exit 0
docker compose config                         # exit 0 (config parse only)
docker info                                   # exit 1 (daemon unavailable; no container run)
render whoami                                 # exit 1 (Bad Gateway; no deployment)
```

(Exact log paths and artifact hashes: `artifacts/e2e/traces/round3_final_evidence_manifest.json`.)

## Honest conclusion

Locally, after the final gap-closure fixes, BriefReady is **READY WITH DOCUMENTED
LIMITATIONS** for self-hosted/demo evaluation: backend, API, browser,
same-origin proxy/CSRF, SRS/Studio, live local Ollama and local PostgreSQL gates
pass fresh. **Hosted Render deployment, hosted PostgreSQL, public HTTPS
incognito E2E, Docker image/Compose runtime, paid provider calls and real NLI
evaluation remain BLOCKED or unverified** and are not claimed as complete. The
new synthetic held-out v2 evaluation shows weak rule generalization and is
reported as negative evidence.
