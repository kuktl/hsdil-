"""The database connection (PostgreSQL: Supabase online, or Docker on this computer).

A "pool" keeps a few connections to the database open and reuses them, which is much
faster than connecting fresh on every request.
"""

import logging
import ssl
from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings

def _ssl_context() -> ssl.SSLContext:
    """Encryption for a database on the internet (Supabase).

    Supabase signs its certificate with its own private authority, which Windows and
    Linux don't know. So by default we encrypt without checking who signed it: the
    same as Supabase's standard "sslmode=require". For the stricter check, download the
    certificate (Supabase → Project Settings → Database → SSL Configuration) and set
    DATABASE_SSL_ROOT_CERT=path/to/prod-ca-2021.crt in .env.
    """
    if settings.DATABASE_SSL_ROOT_CERT:
        return ssl.create_default_context(cafile=settings.DATABASE_SSL_ROOT_CERT)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


# The local Docker database doesn't use encryption, so we only switch it on for remote ones.
_connect_args = {} if settings.database_is_local else {"ssl_context": _ssl_context()}
# If the network to the database dies mid-request, give up after 20 seconds (and answer with an
# error the app can retry) instead of hanging much longer.
_connect_args["timeout"] = 20

engine = create_engine(
    settings.DATABASE_URL,
    # Supabase's free "session pooler" allows only 15 connections in TOTAL, shared by every
    # running copy of the backend, scripts and tests. So each copy keeps at most
    # DATABASE_MAX_CONNECTIONS (default 5) open; requests beyond that wait a moment for a free one.
    pool_size=settings.DATABASE_MAX_CONNECTIONS,
    max_overflow=0,
    pool_timeout=30,
    pool_pre_ping=True,   # check a connection still works before using it; if not, open a new one
    # Supabase closes connections that sit unused for a few minutes. Replacing ours after
    # 3 minutes means we usually swap them before Supabase drops them.
    pool_recycle=180,
    connect_args=_connect_args,
)

# When Supabase has already dropped an idle connection, the library still tries to say
# "goodbye" on it, fails, and prints a long traceback, even though it then simply opens a
# new connection and the request succeeds. That message is noise, so it's hidden.
# Real database problems still show up: as a failed request (✖ FAILED) or at startup.
logging.getLogger("sqlalchemy.pool").setLevel(logging.CRITICAL)


@event.listens_for(engine, "connect")
def _use_utc(dbapi_connection, _record) -> None:
    """All dates are stored in UTC, whatever the database server's own time zone is."""
    cursor = dbapi_connection.cursor()
    cursor.execute("SET TIME ZONE 'UTC'")
    cursor.close()
    dbapi_connection.commit()


def explain_db_error(e: BaseException) -> str:
    """Turns a connection error into one readable sentence.
    pg8000 gives PostgreSQL's errors as a dict, e.g. {"C": "28P01", "M": "password authentication failed"}."""
    err = e.__cause__ or e
    if err.args and isinstance(err.args[0], dict):
        return str(err.args[0].get("M", err.args[0]))
    return (str(err).splitlines() or [type(err).__name__])[0][:300]


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Gives each request its own database session, and always closes it afterwards.

    Used in routes like:  def handler(db: Session = Depends(get_db))
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
