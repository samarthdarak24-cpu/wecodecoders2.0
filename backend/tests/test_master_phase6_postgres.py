"""Phase 6: real PostgreSQL verification (opt-in and skip-clean).

This suite never falls back to SQLite. Every test is skipped unless
``BRIEFREADY_TEST_POSTGRES_URL`` points at a disposable PostgreSQL database,
for example::

    postgresql+psycopg://postgres:password@127.0.0.1:5432/briefready_test

When the variable is set the test verifies, against the real server:

1. the URL really is PostgreSQL (SQLite or any other scheme fails loudly);
2. ``python -m alembic upgrade head`` succeeds and ``alembic current`` reports
   the repository head revision;
3. every ORM table (including the Round 3 auth / scope-ledger / studio tables)
   exists in the migrated database and ``alembic_version`` stores the head;
4. throwaway user / workspace / audit-event rows can be inserted and read back
   inside a transaction that is always rolled back, proving real read/write
   access without leaving test data behind.

Optional imports (alembic, SQLAlchemy, psycopg, the app models) happen inside
the test body so collection stays safe when only SQLite tooling is installed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
POSTGRES_ENV_VAR = "BRIEFREADY_TEST_POSTGRES_URL"
RAW_POSTGRES_URL = (os.environ.get(POSTGRES_ENV_VAR) or "").strip()

pytestmark = pytest.mark.skipif(
    not RAW_POSTGRES_URL,
    reason=f"{POSTGRES_ENV_VAR} is not set; real PostgreSQL verification skipped",
)

# Tables that must exist after `alembic upgrade head` (Round 2 core, Round 3
# auth/collaboration, living scope ledger and Project Studio).
KEY_TABLES = (
    "alembic_version",
    "users",
    "user_sessions",
    "workspaces",
    "workspace_memberships",
    "workspace_invitations",
    "project_access",
    "audit_events",
    "requests",
    "analyses",
    "briefs",
    "requirements",
    "findings",
    "source_messages",
    "scope_change_sets",
    "scope_change_items",
    "scope_change_decisions",
    "projects",
    "planning_sessions",
    "build_jobs",
    "generated_files",
    "file_versions",
    "usage_records",
)


def _sqlalchemy_url(raw_url: str) -> str:
    """Validate the target is PostgreSQL and select the installed psycopg 3 driver."""
    lowered = raw_url.lower()
    if lowered.startswith("sqlite"):
        pytest.fail(f"{POSTGRES_ENV_VAR} must point at real PostgreSQL, not SQLite")
    if lowered.startswith(("postgres://", "postgresql://")):
        return "postgresql+psycopg://" + raw_url.split("://", 1)[1]
    if lowered.startswith("postgresql+psycopg://"):
        return raw_url
    if lowered.startswith("postgresql+psycopg2://"):
        return raw_url
    scheme = raw_url.split(":", 1)[0]
    pytest.fail(f"{POSTGRES_ENV_VAR} must be a postgresql:// URL, got scheme {scheme!r}")
    raise AssertionError("unreachable")


def _alembic_env(database_url: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "DATABASE_URL": database_url,
            "SEED_DEMO_ACCOUNTS": "false",
            "LLM_PROVIDER": "none",
            "LLM_API_KEY": "",
            "LLM_BASE_URL": "",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    for key in ("OPENAI_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY"):
        env[key] = ""
    return env


def _run_alembic(args: list[str], env: dict[str, str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _repository_heads() -> set[str]:
    pytest.importorskip("alembic", reason="alembic is required for the PostgreSQL migration test")
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    return set(ScriptDirectory.from_config(config).get_heads())


def test_alembic_upgrade_and_row_roundtrip_on_real_postgres():
    pytest.importorskip("sqlalchemy", reason="SQLAlchemy is required for the PostgreSQL test")
    psycopg = pytest.importorskip("psycopg", reason="psycopg 3 is required for the PostgreSQL test")
    assert getattr(psycopg, "__version__", "")

    database_url = _sqlalchemy_url(RAW_POSTGRES_URL)
    expected_heads = _repository_heads()
    assert expected_heads, "alembic repository has no head revision"
    env = _alembic_env(database_url)

    upgrade = _run_alembic(["upgrade", "head"], env)
    assert upgrade.returncode == 0, f"alembic upgrade head failed:\n{upgrade.stdout}\n{upgrade.stderr}"

    current = _run_alembic(["current"], env)
    assert current.returncode == 0, f"alembic current failed:\n{current.stdout}\n{current.stderr}"
    current_output = current.stdout + current.stderr
    for head in sorted(expected_heads):
        assert head in current_output, f"alembic current did not report head {head}:\n{current_output}"

    from sqlalchemy import create_engine, inspect, select, text
    from sqlalchemy.exc import SQLAlchemyError

    from app import models  # noqa: F401 - registers every ORM table on Base.metadata
    from app.database import Base

    expected_tables = set(Base.metadata.tables.keys())
    engine = create_engine(database_url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            assert connection.dialect.name == "postgresql"
            server_version = connection.execute(text("select version()")).scalar_one()
            assert "PostgreSQL" in server_version, server_version

            tables = set(inspect(connection).get_table_names())
            missing_key = sorted(set(KEY_TABLES) - tables)
            assert not missing_key, f"key tables missing after migration: {missing_key}"
            missing_orm = sorted(expected_tables - tables)
            assert not missing_orm, f"ORM tables missing after migration: {missing_orm}"

            stored_heads = set(connection.execute(text("select version_num from alembic_version")).scalars())
            assert stored_heads == expected_heads, (stored_heads, expected_heads)

            # SQLAlchemy 2.0 autobegins a transaction for the read queries
            # above; close that read-only transaction before opening the
            # disposable write transaction (begin() would otherwise raise
            # "connection has already initialized a Transaction").
            connection.rollback()
            # Throwaway rows are written inside a transaction that is always
            # rolled back, so the target database is left as it was found.
            transaction = connection.begin()
            try:
                suffix = uuid.uuid4().hex[:12]
                stamp = "2026-12-25T00:00:00+00:00"
                user_id = f"pg-user-{suffix}"
                workspace_id = f"pg-ws-{suffix}"
                audit_id = f"pg-audit-{suffix}"
                connection.execute(
                    models.User.__table__.insert().values(
                        id=user_id,
                        email=f"pg-verify-{suffix}@example.test",
                        name="PostgreSQL verification",
                        password_hash="",
                        status="active",
                        created_at=stamp,
                        updated_at=stamp,
                    )
                )
                connection.execute(
                    models.Workspace.__table__.insert().values(
                        id=workspace_id,
                        name="PostgreSQL verification workspace",
                        slug=f"pg-verify-{suffix}",
                        owner_id=user_id,
                        settings_json="{}",
                        created_at=stamp,
                        updated_at=stamp,
                    )
                )
                connection.execute(
                    models.AuditEvent.__table__.insert().values(
                        id=audit_id,
                        workspace_id=workspace_id,
                        actor_user_id=user_id,
                        actor_label="postgres-verification",
                        action="postgres.roundtrip",
                        target_type="workspace",
                        target_id=workspace_id,
                        detail_json="{}",
                        created_at=stamp,
                        prev_hash="",
                        event_hash="",
                    )
                )
                workspace_name = connection.execute(
                    select(models.Workspace.__table__.c.name).where(models.Workspace.__table__.c.id == workspace_id)
                ).scalar_one()
                assert workspace_name == "PostgreSQL verification workspace"
                audit_action = connection.execute(
                    select(models.AuditEvent.__table__.c.action).where(models.AuditEvent.__table__.c.id == audit_id)
                ).scalar_one()
                assert audit_action == "postgres.roundtrip"
            finally:
                transaction.rollback()
    except SQLAlchemyError as exc:  # pragma: no cover - only on an unreachable/broken target
        pytest.fail(f"could not verify real PostgreSQL via {POSTGRES_ENV_VAR}: {exc.__class__.__name__}: {exc}")
    finally:
        engine.dispose()
