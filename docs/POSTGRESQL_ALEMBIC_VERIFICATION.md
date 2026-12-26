# PostgreSQL and Alembic verification

> **Status note (2026-12-26 final gap closure): local real PostgreSQL 16.2 verified again on final code. Hosted PostgreSQL/Docker remain BLOCKED.**
> The repository head is **`f4b2a9c7d1e3`** (41 tables including `alembic_version`).
> On the final pass (2026-12-25 UTC evening; local date 2026-12-26) a fresh
> throwaway **local** PostgreSQL 16.2 server (`pgserver`, `127.0.0.1:52188`) was
> verified with two databases: `briefready_final_verify` for the migration/API/
> pytest/persistence path and `briefready_migration_roundtrip` for the
> downgrade/re-upgrade path. Results: `alembic upgrade head` ran
> `eea9aefef66b → 7c1d9e4a2b6f → f4b2a9c7d1e3`; `alembic check` clean; metadata
> drift comparison found **0 missing/extra tables, columns or indexes**;
> `alembic downgrade base` then `alembic upgrade head` succeeded and returned
> head `f4b2a9c7d1e3`; `evaluations/verify_postgres.py` returned `ok: true`;
> `tests/test_master_phase6_postgres.py` passed; full backend gate with local
> Ollama and PostgreSQL enabled reported **258 passed, 0 failed, 0 skipped (1 warning) in 356.72s (0:05:56)**; after stopping and
> restarting the same PostgreSQL data directory the row counts were identical
> (`users 1, workspaces 1, requests 1, briefs 1, analyses 1`). The throwaway
> server and data directory were removed afterward.
> **Evidence:** `artifacts/e2e/traces/postgres_final_gap_verification.log`,
> `artifacts/e2e/traces/postgres_verification_final_gap.json`,
> `artifacts/e2e/traces/pytest_postgres_final_gap.log`,
> `artifacts/e2e/traces/pytest_backend_final_gap.log`.
> **No hosted PostgreSQL (Supabase/Render), Docker/Compose stack or public
> deployment was verified; those remain BLOCKED / pending.** See
> [`DEPLOY_RENDER.md`](DEPLOY_RENDER.md), [`DEPLOYMENT_READINESS_REPORT.md`](DEPLOYMENT_READINESS_REPORT.md)
> and [`FINAL_RELEASE_READINESS_REPORT.md`](FINAL_RELEASE_READINESS_REPORT.md).
> The earlier 2026-12-25 Round 3 verification below is kept as history.

Historical Round 3 verification (2026-12-25, earlier pass): Date 2026-12-25

Historical Round 2 verification: Date 2026-12-20
Backend: `backend/`
Migration revision verified in the 2026-12-20 section: `eea9aefef66b` (`initial schema`)
Current repository head: `f4b2a9c7d1e3` (Round 3; verified locally on PostgreSQL 2026-12-25)

## Round 3 verification (2026-12-25, fresh, local real PostgreSQL 16.2)

- **Server:** real local PostgreSQL 16.2 (`x86_64-pc-mingw64`) started via the `pgserver` package on `127.0.0.1:55983`; temporary server stopped after verification. No hosted/cloud database was used.
- **Alembic cycle on fresh database `briefready_r3_verify`:**
  - `alembic upgrade head` ran `eea9aefef66b → 7c1d9e4a2b6f → f4b2a9c7d1e3`; `alembic current` = `f4b2a9c7d1e3 (head)`.
  - `alembic check` → “No new upgrade operations detected”.
  - `alembic downgrade base` succeeded, then `alembic upgrade head` succeeded again and `current` = head.
- **Schema:** 41 tables (40 ORM tables + `alembic_version`), including all Round 3 auth/workspace/scope/studio tables; workspace indexes `ix_requests_workspace_id`, `ix_briefs_workspace_id`, `ix_projects_workspace_id` present.
- **API workflow (`evaluations/verify_postgres.py`, `ok: true`):** dialect `postgresql`, server `[16, 2]`, health 200, auth register/me 200, 12 requirements, 9 findings, engine deterministic / prompt v2, findings/brief/export/approve/usage/summary endpoints 200, `approved: true`; persisted rows `requests 1, requirements 12, findings 9, briefs 1, users 1, workspaces 1, source_messages 1, audit_events 4`.
- **Opt-in pytest:** `tests/test_master_phase6_postgres.py` passed 1/1 in 5.07 s against fresh `briefready_r3_test`; the full `pytest -o addopts="" -q -rs` with `BRIEFREADY_TEST_POSTGRES_URL` pointing at fresh `briefready_r3_full2` and `BRIEFREADY_TEST_OLLAMA=1` reported **237 passed, 0 failed, 0 skipped** in 154.24 s.
- **Evidence:** `artifacts/e2e/traces/postgres_round3_verification.log`, `postgres_verification_round3.json` (SHA-256 `7db78def422588c82379c570e85d344772b6206464c26b5469f661702c9928d7`), `pytest_postgres_round3.log`; mirror `backend/evaluations/results/postgres_verification_round3.json`; overall summary in `docs/ROUND3_MASTER_REPAIR_FINAL_REPORT.md`.

## What was verified (2026-12-20, Round 2 history)

1. Alembic is now configured in the repository:
   - `backend/alembic.ini`
   - `backend/alembic/env.py` (reads `DATABASE_URL` from application settings)
   - `backend/alembic/versions/eea9aefef66b_initial_schema.py` (13 application tables)
2. The initial migration was generated from the ORM metadata and reviewed.
3. `alembic upgrade head` and `alembic downgrade base` were executed on:
   - SQLite (`sqlite:///./alembic_tmp.db`)
   - a real PostgreSQL 16.2 server
4. A full API workflow was executed against PostgreSQL through FastAPI `TestClient`:
   create request -> analyze -> findings -> brief -> export -> approve -> usage endpoints.

## Environment

- PostgreSQL server: `PostgreSQL 16.2 on x86_64-pc-mingw64`, started locally with the
  `pgserver` package (a real PostgreSQL server binary) on `127.0.0.1:54411`.
- Docker was **not** available in this environment: the Docker CLI exists, but the
  Docker Desktop engine is not running. No Docker/Compose verification was performed.
- No hosted/cloud PostgreSQL instance was available, so this is local real-PostgreSQL
  verification only.

## Commands and observed results

```bash
# SQLite
DATABASE_URL=sqlite:///./alembic_tmp.db python -m alembic upgrade head
DATABASE_URL=sqlite:///./alembic_tmp.db python -m alembic downgrade base

# PostgreSQL
export DATABASE_URL="postgresql+psycopg://postgres:@127.0.0.1:54411/postgres"
python -m alembic upgrade head
python -m alembic current
python -m alembic downgrade base
python -m alembic upgrade head
LLM_PROVIDER=none NLI_ENABLED=false python evaluations/verify_postgres.py
```

Observed output:

- SQLite: `Running upgrade -> eea9aefef66b, initial schema`, `current` = `eea9aefef66b (head)`, downgrade succeeded.
- PostgreSQL: `Context impl PostgresqlImpl`, `Will assume transactional DDL`,
  `Running upgrade -> eea9aefef66b, initial schema`, `current` = `eea9aefef66b (head)`.
- Tables after migration (14 including `alembic_version`):
  `analyses, audits, briefs, comments, dependencies, feedback, findings,
  proposed_changes, questions, requests, requirements, segments, usage_records`.
- API verification (`evaluations/results/postgres_verification.json`):
  - dialect `postgresql`
  - `GET /api/health` -> 200
  - `POST /api/requests` -> 201
  - `POST /api/requests/{id}/analyze` -> 200, 17 requirements, 13 findings,
    engine `deterministic`, prompt version `v2`
  - findings/brief/export/approve -> 200, `approved: true`
  - `GET /api/requests/{id}/usage` -> 200
  - `GET /api/usage/summary` -> 200
  - rows persisted: requests 1, requirements 17, findings 13, briefs 1

## Real bug found by PostgreSQL verification

The first PostgreSQL run failed with:

```text
sqlalchemy.exc.DataError: (psycopg.errors.StringDataRightTruncation)
value too long for type character varying(36)
```

Cause: generated IDs for missing decisions were
`missing_<8 hex>_<30-char slug>` = up to 47 characters, while every `id` column is
`VARCHAR(36)`. SQLite does not enforce `VARCHAR` length, so this bug was invisible in
SQLite tests and would have failed on PostgreSQL in production.

Fix in `app/services/pipeline.py`: the slug is now capped at 18 characters, keeping the
full ID at most 35 characters. After the fix, the same PostgreSQL workflow completed
successfully.

## Limitations and remaining work

- **Round 3 migrations re-verification (updated 2026-12-25):** `7c1d9e4a2b6f` and
  `f4b2a9c7d1e3`, plus the Round 3 authentication/workspace/scope tables and
  indexes, were subsequently verified on a **local** real PostgreSQL 16.2 server
  (see the Round 3 section above; head `f4b2a9c7d1e3`, 41 tables, 237 passed with
  opt-in gates). Hosted/cloud PostgreSQL (Supabase/Render) and Docker PostgreSQL
  have **not** been verified; re-run the Alembic cycle and API verification on the
  hosted instance before production use.
- `init_db()` still calls `Base.metadata.create_all()` on application startup. This keeps
  local/SQLite startup convenient, but in production the migration path
  (`alembic upgrade head`) should be the source of truth and `create_all` should be
  disabled or made opt-in so schema drift is not hidden.
- No PostgreSQL-specific load, concurrency or failover testing was performed.
- The pytest suite still runs against an isolated SQLite file by default (`tests/conftest.py`);
  the PostgreSQL check is a separate verification script (`evaluations/verify_postgres.py`)
  plus the opt-in `tests/test_master_phase6_postgres.py`, which only runs when
  `BRIEFREADY_TEST_POSTGRES_URL` points at a disposable PostgreSQL database.
- No cloud-managed PostgreSQL (RDS/Cloud SQL/Supabase/etc.) was provisioned or verified.
