from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings

settings = get_settings()
is_sqlite = settings.database_url.startswith("sqlite")
connect_args = {"check_same_thread": False} if is_sqlite else {}

# Server-side poolers (Supabase/PgBouncer) close idle connections. Without
# pre-ping, SQLAlchemy reuses a dead socket and the request fails with
# "server closed the connection unexpectedly". Pre-ping validates each
# connection before use; recycle bounds its lifetime.
engine = create_engine(
    settings.database_url,
    connect_args=connect_args,
    future=True,
    **(
        {}
        if is_sqlite
        else {"pool_pre_ping": True, "pool_recycle": 300, "pool_size": 5, "max_overflow": 5}
    ),
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_r3_columns() -> None:
    """Additive, idempotent schema upgrade for databases created before Round 3.

    ``create_all`` creates new tables but never alters existing ones, so the
    additive Round 3 columns are added here for SQLite/PostgreSQL. Existing
    Round 2 rows are preserved and backfilled by ``services.bootstrap``.
    """
    from sqlalchemy import inspect, text

    additions: dict[str, list[tuple[str, str]]] = {
        "requests": [
            ("workspace_id", "VARCHAR(36)"),
            ("created_by", "VARCHAR(36)"),
            ("domain_override", "VARCHAR(60) DEFAULT ''"),
            ("domain_confirmed", "BOOLEAN DEFAULT FALSE"),
        ],
        "projects": [
            ("workspace_id", "VARCHAR(36)"),
            ("created_by", "VARCHAR(36)"),
        ],
        "briefs": [
            ("workspace_id", "VARCHAR(36)"),
            ("approved_by", "VARCHAR(160) DEFAULT ''"),
            ("approved_by_user_id", "VARCHAR(36)"),
            ("approved_at", "VARCHAR(40)"),
            ("parent_version", "INTEGER"),
            ("source", "VARCHAR(30) DEFAULT 'analysis'"),
            ("change_set_id", "VARCHAR(36)"),
        ],
        "scope_change_items": [
            ("baseline_json", "TEXT DEFAULT '{}'"),
            ("proposed_json", "TEXT DEFAULT '{}'"),
        ],
    }
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, columns in additions.items():
            if not inspector.has_table(table):
                continue
            existing = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl in columns:
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def init_db() -> None:
    from app import models  # noqa: F401  (register tables)

    Base.metadata.create_all(bind=engine)
    _ensure_r3_columns()
    try:
        from app.services.bootstrap import bootstrap_round3

        bootstrap_round3()
    except Exception as exc:  # pragma: no cover - keep app bootable, log clearly
        import logging

        logging.getLogger("briefready").exception("Round 3 bootstrap failed: %s", exc)
