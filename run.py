"""Server entry point: `python run.py`.

Runs preflight checks (settings, database, migrations, port), then starts uvicorn. On a
developer's laptop the server is restarted whenever a file under app/ changes.
"""

import socket
import subprocess
import sys
import time
from pathlib import Path

import uvicorn
from sqlalchemy import text

from alembic.config import Config
from alembic.script import ScriptDirectory
from app.logger import bold, gray, log, magenta, yellow

UVICORN_OPTIONS = {
    "host": "0.0.0.0",
    "access_log": False,  # requests are logged by the app middleware
    "log_level": "warning",
    "proxy_headers": True,
    "forwarded_allow_ips": "*",
}


def serve(port: int) -> None:
    """Listen on IPv4 and IPv6 together where the system allows it.

    On Windows "localhost" resolves to ::1 first; with an IPv4-only socket every new
    connection to http://localhost waited ~200 ms before falling back to 127.0.0.1.
    """
    if socket.has_dualstack_ipv6():
        sock = socket.create_server(("", port), family=socket.AF_INET6, dualstack_ipv6=True)
        config = uvicorn.Config("app.main:app", **{k: v for k, v in UVICORN_OPTIONS.items() if k != "host"})
        uvicorn.Server(config).run(sockets=[sock])
    else:
        uvicorn.run("app.main:app", **UVICORN_OPTIONS, port=port)


def fail(problem: str, fixes: list[str]) -> None:
    log.error("STARTUP", problem)
    log.plain(yellow("\n  How to fix it:"))
    for i, fix in enumerate(fixes, 1):
        log.plain(f"    {i}. {fix}")
    log.plain()
    sys.exit(1)


def check_database(engine, settings) -> None:
    from app.database import explain_db_error

    where = engine.url.render_as_string(hide_password=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:
        if settings.database_is_local:
            fixes = [
                "Start Docker Desktop and wait until the engine is running.",
                "Start the database: docker start haldi-postgres (or run: python local.py)",
            ]
        else:
            fixes = [
                "Check DATABASE_URL in .env (Supabase > Connect > Session pooler).",
                "If the password contains @ # / ? %, URL-encode it or reset it to letters and digits.",
                "Check that the Supabase project is not paused.",
                "Check your internet connection.",
            ]
        fail(f"Can't connect to the database at {where}\n           {explain_db_error(e)}", fixes)
    log.success("STARTUP", f"Connected to {where}")


def check_migrations(engine) -> None:
    head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    try:
        with engine.connect() as conn:
            current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        current = None
    if current != head:
        fail("Database schema is not up to date", ["Run: alembic upgrade head", "Then start again: python run.py"])
    log.success("STARTUP", f"Database schema is at revision {current}")


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _code_snapshot() -> dict[Path, float]:
    return {p: p.stat().st_mtime for p in Path("app").rglob("*.py")}


def run_with_auto_restart(port: int) -> None:
    """Run the server in a child process and restart it on code changes.

    Used instead of uvicorn --reload, which is unreliable in Windows terminals.
    """
    cmd = [sys.executable, "run.py", "--serve", str(port)]
    server = subprocess.Popen(cmd)
    snapshot = _code_snapshot()
    try:
        while True:
            time.sleep(0.5)
            current = _code_snapshot()
            if current != snapshot:
                snapshot = current
                log.info("RESTART", "Code changed, restarting the server...")
                server.terminate()
                server.wait()
                server = subprocess.Popen(cmd)
            elif server.poll() is not None:
                log.error("RESTART", "The server exited with an error (see above). Waiting for a code change...")
                while _code_snapshot() == snapshot:
                    time.sleep(0.5)
                snapshot = _code_snapshot()
                log.info("RESTART", "Code changed, starting the server...")
                server = subprocess.Popen(cmd)
    except KeyboardInterrupt:
        # Ctrl+C reaches the child too; give it time to shut down cleanly.
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


def main() -> None:
    log.plain()
    log.plain(bold(magenta("  Haldi Matrimony backend")))
    log.plain(gray("  FastAPI + PostgreSQL"))
    log.plain()

    from app.config import settings
    from app.database import engine

    log.success("STARTUP", f"Settings loaded (environment: {settings.ENVIRONMENT}, port: {settings.PORT})")
    check_database(engine, settings)
    check_migrations(engine)
    if port_in_use(settings.PORT):
        fail(
            f"Port {settings.PORT} is already in use",
            [
                "Stop the other server (Ctrl+C in its terminal), or",
                f"set PORT in .env to another value, e.g. {settings.PORT + 1}.",
            ],
        )
    engine.dispose()

    if settings.ENVIRONMENT == "staging":
        providers = f"OTP={settings.OTP_PROVIDER}, payments={settings.PAYMENT_PROVIDER}"
        log.warn("STARTUP", f"STAGING ({providers}). Not for real users.")
    if settings.is_server:
        serve(settings.PORT)
    else:
        run_with_auto_restart(settings.PORT)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--serve":
        serve(int(sys.argv[2]))
    else:
        main()
