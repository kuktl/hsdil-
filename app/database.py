"""Database engine and per-request sessions."""

import logging
import ssl
from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings


def _ssl_context() -> ssl.SSLContext:
    """TLS for remote databases.

    Supabase uses its own CA, so without DATABASE_SSL_ROOT_CERT the connection is encrypted
    but the certificate isn't verified (equivalent to libpq's sslmode=require).
    """
    if settings.DATABASE_SSL_ROOT_CERT:
        return ssl.create_default_context(cafile=settings.DATABASE_SSL_ROOT_CERT)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


_connect_args: dict = {"timeout": 20}
if not settings.database_is_local:
    _connect_args["ssl_context"] = _ssl_context()

engine = create_engine(
    settings.DATABASE_URL,
    pool_size=settings.DATABASE_MAX_CONNECTIONS,
    max_overflow=0,
    pool_timeout=30,
    pool_pre_ping=True,
    pool_recycle=180,  # the Supabase pooler drops idle connections after a few minutes
    connect_args=_connect_args,
)

# The pool logs a traceback when closing a connection the server already dropped; the
# connection is replaced transparently, so this is noise.
logging.getLogger("sqlalchemy.pool").setLevel(logging.CRITICAL)


@event.listens_for(engine, "connect")
def _use_utc(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("SET TIME ZONE 'UTC'")
    cursor.close()
    dbapi_connection.commit()


def explain_db_error(e: BaseException) -> str:
    """One-line description of a connection error (pg8000 reports server errors as a dict)."""
    err = e.__cause__ or e
    if err.args and isinstance(err.args[0], dict):
        return str(err.args[0].get("M", err.args[0]))
    return (str(err).splitlines() or [type(err).__name__])[0][:300]


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
