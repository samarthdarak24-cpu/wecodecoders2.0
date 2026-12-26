"""Round 3 follow-up: workspace_id indexes + scope change baseline columns

Revision ID: f4b2a9c7d1e3
Revises: 7c1d9e4a2b6f
Create Date: 2026-12-25 12:00:00.000000

``alembic check`` against the ORM metadata on a fresh ``head`` database
reported two missing indexes introduced by revision ``7c1d9e4a2b6f``:

* ``ix_requests_workspace_id`` on ``requests(workspace_id)``
* ``ix_briefs_workspace_id`` on ``briefs(workspace_id)``

The same revision also adds ``workspace_id`` to a pre-existing ``projects``
table (when upgrading a Round 2 database) without the index declared on the
model, so ``ix_projects_workspace_id`` is reconciled here as well.

``scope_change_items.baseline_json`` / ``proposed_json`` are also added when
that table already existed without them, mirroring the idempotent bootstrap in
``app.database._ensure_r3_columns``. Every step is guarded by introspection so
the revision is safe on fresh databases and on upgraded Round 2 databases.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "f4b2a9c7d1e3"
down_revision: Union[str, None] = "7c1d9e4a2b6f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_requests_workspace_id", "requests", ["workspace_id"]),
    ("ix_briefs_workspace_id", "briefs", ["workspace_id"]),
    ("ix_projects_workspace_id", "projects", ["workspace_id"]),
)

_ADDED_COLUMNS: dict[str, list[tuple[str, sa.Column]]] = {
    "scope_change_items": [
        ("baseline_json", sa.Column("baseline_json", sa.Text(), nullable=False, server_default="{}")),
        ("proposed_json", sa.Column("proposed_json", sa.Text(), nullable=False, server_default="{}")),
    ],
}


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

    for index_name, table_name, columns in _INDEXES:
        if table_name not in existing_tables:
            continue
        existing_indexes = {index["name"] for index in inspector.get_indexes(table_name)}
        if index_name not in existing_indexes:
            op.create_index(index_name, table_name, columns, unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())

    for index_name, table_name, _columns in reversed(_INDEXES):
        if table_name not in existing_tables:
            continue
        existing_indexes = {index["name"] for index in inspector.get_indexes(table_name)}
        if index_name in existing_indexes:
            op.drop_index(index_name, table_name=table_name)

    for table_name, columns in _ADDED_COLUMNS.items():
        if table_name not in existing_tables:
            continue
        present = {column["name"] for column in inspector.get_columns(table_name)}
        for name, _column in reversed(columns):
            if name in present:
                op.drop_column(table_name, name)
