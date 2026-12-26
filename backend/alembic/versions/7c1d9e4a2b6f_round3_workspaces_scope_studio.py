"""Round 3 schema: workspaces/auth, living scope ledger, studio tables, Round 2 column upgrades

Revision ID: 7c1d9e4a2b6f
Revises: eea9aefef66b
Create Date: 2026-12-25 00:00:00.000000

The original revision (``eea9aefef66b``) only contained the Round 2 core
tables. Round 3 adds:

* additive columns on ``requests`` / ``briefs`` / ``projects`` (workspace
  ownership, approval metadata, domain confirmation) — existing rows are kept
  and receive safe defaults;
* the collaboration tables (users, sessions, workspaces, memberships,
  invitations, project access overrides, hash-chained audit events);
* the living scope ledger tables (source messages, change sets, items,
  decisions);
* the Project Studio tables that previously existed only through
  ``Base.metadata.create_all``.

Every step is guarded with an inspector so the migration is safe both on a
fresh database at ``eea9aefef66b`` and on a Round 2 database where the app had
already created some tables via ``create_all``.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "7c1d9e4a2b6f"
down_revision: Union[str, None] = "eea9aefef66b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tables that exist in the initial revision and must never be dropped.
_INITIAL_TABLES = {
    "requests",
    "analyses",
    "audits",
    "comments",
    "dependencies",
    "feedback",
    "requirements",
    "segments",
    "briefs",
    "findings",
    "proposed_changes",
    "questions",
    "usage_records",
}

# Columns added to pre-existing Round 2 tables. Each entry is
# (column name, sa.Column definition). Missing columns are added; existing
# columns are left untouched.
_ADDED_COLUMNS: dict[str, list[tuple[str, sa.Column]]] = {
    "requests": [
        ("workspace_id", sa.Column("workspace_id", sa.String(length=36), nullable=True)),
        ("created_by", sa.Column("created_by", sa.String(length=36), nullable=True)),
        ("domain_override", sa.Column("domain_override", sa.String(length=60), nullable=False, server_default="")),
        ("domain_confirmed", sa.Column("domain_confirmed", sa.Boolean(), nullable=False, server_default=sa.false())),
    ],
    "projects": [
        ("workspace_id", sa.Column("workspace_id", sa.String(length=36), nullable=True)),
        ("created_by", sa.Column("created_by", sa.String(length=36), nullable=True)),
    ],
    "briefs": [
        ("workspace_id", sa.Column("workspace_id", sa.String(length=36), nullable=True)),
        ("approved_by", sa.Column("approved_by", sa.String(length=160), nullable=False, server_default="")),
        ("approved_by_user_id", sa.Column("approved_by_user_id", sa.String(length=36), nullable=True)),
        ("approved_at", sa.Column("approved_at", sa.String(length=40), nullable=True)),
        ("parent_version", sa.Column("parent_version", sa.Integer(), nullable=True)),
        ("source", sa.Column("source", sa.String(length=30), nullable=False, server_default="analysis")),
        ("change_set_id", sa.Column("change_set_id", sa.String(length=36), nullable=True)),
    ],
}


def _metadata():
    # Imported lazily so ``alembic`` can load the revision without a configured
    # application database at import time.
    from app import models  # noqa: F401  (register all tables)
    from app.database import Base

    return Base.metadata


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for table_name, columns in _ADDED_COLUMNS.items():
        if table_name not in existing_tables:
            continue
        present = {column["name"] for column in inspector.get_columns(table_name)}
        for name, column in columns:
            if name not in present:
                op.add_column(table_name, column)

    metadata = _metadata()
    for table in metadata.sorted_tables:
        if table.name in existing_tables:
            continue
        table.create(bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    metadata = _metadata()
    existing_tables = set(inspect(bind).get_table_names())

    # 1. Drop every table this revision introduced (studio + Round 3).
    for table in reversed(metadata.sorted_tables):
        if table.name in _INITIAL_TABLES or table.name not in existing_tables:
            continue
        table.drop(bind, checkfirst=True)

    # 2. Remove the columns added to Round 2 core tables.
    for table_name in ("briefs", "requests"):
        present = {column["name"] for column in inspect(bind).get_columns(table_name)}
        for name, _column in reversed(_ADDED_COLUMNS[table_name]):
            if name in present:
                op.drop_column(table_name, name)
