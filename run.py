"""Starts the server:   python run.py

Before starting, it checks step by step that everything it needs is ready
(settings, database, tables, free port), and prints exactly how to fix anything
that isn't. In development it restarts by itself when you save a .py file.
"""

import socket
import subprocess
import sys
import time
from pathlib import Path

import uvicorn
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.logger import bold, gray, log, magenta, yellow


def fail(problem: str, fixes: list[str]) -> None:
    log.error("STARTUP", problem)
    log.plain(yellow("\n  How to fix it:"))
    for i, fix in enumerate(fixes, 1):
        log.plain(f"    {i}. {fix}")
    log.plain()
    sys.exit(1)


def database_name(settings) -> str:
    """ "Supabase" or "local PostgreSQL (Docker)", for messages."""
    host = settings.DATABASE_URL.split("@")[-1]
    if "supabase" in host:
        return "Supabase"
    return "local PostgreSQL (Docker)" if settings.database_is_local else "PostgreSQL"


def check_database(engine, settings) -> None:
    where = engine.url.render_as_string(hide_password=True)
    name = database_name(settings)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        log.success("STARTUP", f"Connected to {name} ({where})")
    except Exception as e:
        from app.database import explain_db_error
        error = explain_db_error(e)
        if settings.database_is_local:
            fixes = ["Start Docker Desktop and wait until it says it's running.",
                     "Start the database: docker start haldi-postgres",
                     "Or run everything in one go: python local.py"]
        else:
            fixes = ["Check DATABASE_URL in .env: copy it again from Supabase → Connect → Session pooler.",
                     "Check the password in it. If it has symbols like @ # / ? %, reset it in Supabase "
                     "(Project Settings → Database) to one with only letters and numbers.",
                     "Check that the Supabase project isn't paused (free projects pause after a week unused).",
                     "Check your internet connection."]
        fail(f"Can't connect to {name} at {where}\n           Database said: {error}", fixes)


def check_migrations(engine) -> None:
    """Compares the migration files in alembic/versions with what the database has."""
    head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    try:
        with engine.connect() as conn:
            current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        current = None  # the table doesn't exist yet: no migrations were ever run
    if current != head:
        fail("The database tables are not up to date (migrations not applied)", [
            "Run: alembic upgrade head",
            "Then start the server again: python run.py",
        ])
    log.success("STARTUP", f"Database tables are up to date (version {current})")


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    log.plain()
    log.plain(bold(magenta("  Haldi Matrimony backend")))
    log.plain(gray("  Python + FastAPI + PostgreSQL (Supabase)"))
    log.plain()

    from app.config import settings  # stops with a clear message if .env is wrong
    from app.database import engine

    log.success("STARTUP", f"Settings loaded from .env (mode: {settings.ENVIRONMENT}, port: {settings.PORT})")
    check_database(engine, settings)
    check_migrations(engine)
    if port_in_use(settings.PORT):
        fail(f"Port {settings.PORT} is already in use: the server is probably already running somewhere else", [
            "Look at your other terminals. If one shows the server running, use that one (or stop it with Ctrl+C).",
            "Still stuck? Close VS Code completely, open it again, and run: python local.py",
            f"Or change PORT in .env to another number, like {settings.PORT + 1}.",
        ])
    engine.dispose()

    if settings.is_production:
        # On the live server: just run, no watching for file changes.
        uvicorn.run("app.main:app", **UVICORN_OPTIONS, port=settings.PORT)
    else:
        run_with_auto_restart(settings.PORT)


UVICORN_OPTIONS = dict(
    host="0.0.0.0",
    access_log=False,          # we print our own, clearer request lines
    log_level="warning",
    proxy_headers=True,        # Railway sits in front of us; needed for correct IPs
    forwarded_allow_ips="*",
)


def _code_snapshot() -> dict[Path, float]:
    """The last-modified time of every .py file in the app folder."""
    return {p: p.stat().st_mtime for p in Path("app").rglob("*.py")}


def run_with_auto_restart(port: int) -> None:
    """Runs the server in a separate process and restarts it whenever a .py file
    in app/ is saved. (We do this ourselves instead of uvicorn's --reload, which
    doesn't work reliably in Windows terminals.)"""
    cmd = [sys.executable, "run.py", "--serve", str(port)]  # see the bottom of this file
    server = subprocess.Popen(cmd)
    snapshot = _code_snapshot()
    try:
        while True:
            time.sleep(0.5)
            current = _code_snapshot()
            changed = [p for p in current if snapshot.get(p) != current[p]] + [p for p in snapshot if p not in current]
            if changed:
                snapshot = current
                log.info("RESTART", f"Code changed ({changed[0].as_posix()}). Restarting the server...")
                server.terminate()
                server.wait()
                server = subprocess.Popen(cmd)
            elif server.poll() is not None:
                # The server stopped by itself (e.g. a typo in the code). Wait for a fix.
                log.error("RESTART", "The server stopped because of an error (see above). "
                                     "Fix the code and save the file: it will start again automatically.")
                while _code_snapshot() == snapshot:
                    time.sleep(0.5)
                snapshot = _code_snapshot()
                log.info("RESTART", "Code changed. Starting the server again...")
                server = subprocess.Popen(cmd)
    except KeyboardInterrupt:
        # Ctrl+C also reaches the server process, which shuts down cleanly by itself.
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--serve":
        # Started by run_with_auto_restart(): just run the server, no checks.
        uvicorn.run("app.main:app", **UVICORN_OPTIONS, port=int(sys.argv[2]))
    else:
        main()
