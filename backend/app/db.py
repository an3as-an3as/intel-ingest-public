from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings

engine = create_engine(get_settings().database_url, pool_pre_ping=True, future=True)
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def _sqlite_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


@contextmanager
def session_scope():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


# Fixed key for pg_advisory_xact_lock. Any constant works as long as nothing
# else in the app uses the same one.
INIT_DB_LOCK_KEY = 7_241_903_118


def init_db(bind=None):
    """Create missing tables.

    The api and the worker both call this at startup. On an empty PostgreSQL
    database, two concurrent create_all calls race on the system catalogs and
    one fails with UniqueViolation (pg_type). A transaction-scoped advisory
    lock makes them take turns: the second caller waits, then finds the
    tables already there and creates nothing.
    """
    from . import models  # noqa: F401  (register tables)

    bind = engine if bind is None else bind
    if bind.dialect.name != "postgresql":
        Base.metadata.create_all(bind)
        return
    with bind.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": INIT_DB_LOCK_KEY})
        Base.metadata.create_all(conn)
