"""Local development bootstrap: `python local.py`.

Creates the virtualenv and .env if missing, starts a local PostgreSQL container when
DATABASE_URL points at localhost, applies migrations, seeds the admin account and starts
the server. Every step is skipped when already done. Uses only the standard library.
"""

import contextlib
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
CONTAINER = "haldi-postgres"
POSTGRES_IMAGE = "postgres:17"
STEPS = 6

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")
if os.name == "nt":
    os.system("")  # enable ANSI colours in the Windows console
_COLOR = sys.stdout.isatty()


def _paint(code: str):
    return lambda s: f"\x1b[{code}m{s}\x1b[0m" if _COLOR else s


gray, red, green, yellow, blue, magenta, cyan, bold = (
    _paint(c) for c in ("90", "31", "32", "33", "34", "35", "36", "1")
)


def _line(icon: str, msg: str) -> None:
    print(f"{gray(time.strftime('%H:%M:%S'))}  {icon} {bold('SETUP'.ljust(9))} {msg}", flush=True)


def info(msg: str) -> None:
    _line(blue("•"), msg)


def ok(msg: str) -> None:
    _line(green("✔"), msg)


def stop(problem: str, fixes: list[str]) -> None:
    _line(red("✖"), problem)
    print(yellow("\n  How to fix it:"))
    for i, fix in enumerate(fixes, 1):
        print(f"    {i}. {fix}")
    print()
    sys.exit(1)


def run(cmd: list[str], quiet: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=quiet, text=True, encoding="utf-8", errors="replace")


def read_env() -> dict[str, str]:
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip()
    return env


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def is_haldi_server(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/health", timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def ensure_packages() -> None:
    info(f"Step 1/{STEPS}: Python packages")
    if not VENV_PY.exists():
        info("Creating .venv...")
        if run([sys.executable, "-m", "venv", ".venv"]).returncode != 0:
            stop("Could not create .venv", ["Install Python 3.12 or newer and check: py --version"])
    probe = "import fastapi, sqlalchemy, alembic, uvicorn, bcrypt, jwt, pg8000, multipart"
    if run([str(VENV_PY), "-c", probe]).returncode != 0:
        info("Installing requirements.txt...")
        if run([str(VENV_PY), "-m", "pip", "install", "-q", "-r", "requirements.txt"], quiet=False).returncode:
            stop("Package installation failed", ["Read the error above and check your internet connection."])
    ok("Python packages are installed")


def ensure_env() -> dict[str, str]:
    info(f"Step 2/{STEPS}: .env file")
    env_file = ROOT / ".env"
    if env_file.exists():
        ok(".env exists")
    else:
        lines = [
            f"JWT_ACCESS_SECRET={secrets.token_hex(48)}" if line.startswith("JWT_ACCESS_SECRET=") else line
            for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        ]
        env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok("Created .env from .env.example with a random JWT secret")
    return read_env()


def ensure_local_postgres(db) -> None:
    user, password, name = unquote(db.username or ""), unquote(db.password or ""), db.path.lstrip("/")
    if run(["docker", "version", "--format", "{{.Server.Version}}"]).returncode != 0:
        stop("Docker is not running", ["Start Docker Desktop, wait for the engine, then run: python local.py"])

    state = run(["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER])
    if state.returncode != 0:
        info(f'Creating container "{CONTAINER}"...')
        r = run([
            "docker", "run", "-d", "--quiet", "--name", CONTAINER,
            "-p", f"{db.port or 5432}:5432",
            "-e", f"POSTGRES_USER={user}", "-e", f"POSTGRES_PASSWORD={password}", "-e", f"POSTGRES_DB={name}",
            "-v", "haldi-postgres-data:/var/lib/postgresql/data",
            POSTGRES_IMAGE,
        ])  # fmt: skip
        if r.returncode != 0:
            print(r.stderr.strip()[-1000:])
            stop("Could not create the PostgreSQL container", ["Check that port 5432 is free."])
    elif state.stdout.strip() != "true":
        run(["docker", "start", CONTAINER])

    for _ in range(60):
        if run(["docker", "exec", CONTAINER, "pg_isready", "-U", user, "-d", name]).returncode == 0:
            break
        time.sleep(2)
    else:
        stop("PostgreSQL did not become ready within 2 minutes", [f"Inspect: docker logs {CONTAINER}"])
    ok(f'Local PostgreSQL is ready (database "{name}")')


def check_remote_database(db) -> None:
    where = "Supabase" if "supabase" in (db.hostname or "") else db.hostname
    probe = (
        "import sys\nfrom sqlalchemy import text\nfrom app.database import engine, explain_db_error\n"
        "try:\n    c = engine.connect(); print(c.execute(text('show server_version')).scalar())\n"
        "except Exception as e:\n    print(explain_db_error(e)); sys.exit(1)"
    )
    r = run([str(VENV_PY), "-c", probe])
    if r.returncode != 0:
        last = (r.stdout or r.stderr).strip().splitlines()[-1:] or ["no message"]
        stop(
            f"Can't connect to {where}: {last[0][:300]}",
            [
                "Copy the connection string again (Supabase > Connect > Session pooler).",
                "If the password contains @ # / ? %, URL-encode it or reset it to letters and digits.",
                "Check that the project is not paused and that you are online.",
            ],
        )
    ok(f"{where} is reachable (PostgreSQL {r.stdout.strip()})")


def main() -> None:
    print(f"\n{bold(magenta('  Haldi Matrimony backend: local setup'))}\n")
    ensure_packages()
    env = ensure_env()

    url = env.get("DATABASE_URL", "")
    if not url.startswith(("postgresql", "postgres://")):
        stop("DATABASE_URL in .env is not a PostgreSQL URL", ["See .env.example for both formats."])
    db = urlparse(url.split("?", 1)[0])
    info(f"Step 3/{STEPS}: Database")
    if db.hostname in ("localhost", "127.0.0.1"):
        ensure_local_postgres(db)
    else:
        check_remote_database(db)

    info(f"Step 4/{STEPS}: Migrations")
    r = run([str(VENV_PY), "-m", "alembic", "upgrade", "head"])
    if r.returncode != 0:
        print(r.stderr[-2000:])
        stop("Migrations failed", ["Run directly for the full error: python -m alembic upgrade head"])
    ok("Database schema is up to date")

    info(f"Step 5/{STEPS}: Admin account")
    r = run([str(VENV_PY), "-m", "scripts.seed_admin"])
    if r.returncode != 0:
        stop("Could not create the admin account", [(r.stderr or r.stdout).strip()[-500:]])
    ok(r.stdout.strip().splitlines()[-1])

    info(f"Step 6/{STEPS}: Server")
    port = int(os.environ.get("PORT") or env.get("PORT", "4001"))
    if port_in_use(port):
        if is_haldi_server(port):
            ok(f"The server is already running: {cyan(f'http://localhost:{port}/docs')}")
            return
        stop(f"Port {port} is used by another program", [f"Set PORT in .env to another value, e.g. {port + 1}."])

    # Let Ctrl+C reach only the server, so it can shut down cleanly.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    sys.exit(subprocess.call([str(VENV_PY), "run.py"]))


if __name__ == "__main__":
    main()
