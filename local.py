"""ONE command to run the whole backend on your computer:   python local.py

It does every step for you, in order, and tells you what it's doing:
  1. Makes sure the Python packages are installed (in the .venv folder)
  2. Makes sure a .env settings file exists
  3. Database: Supabase (online) needs nothing here; a local database is started in Docker
  4. Checks that the database answers
  5. Creates/updates the database tables (migrations)
  6. Makes sure the first Admin account exists
  7. Starts the server (with auto-restart when you save a file)

Safe to run every day: steps that are already done are simply skipped.
This file only uses Python's built-in tools, so it works before anything is installed.
"""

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
POSTGRES_IMAGE = "postgres:17"  # Supabase also runs PostgreSQL 17

# ---------------------------------------------------------------- printing
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
except Exception:
    pass
if os.name == "nt":
    os.system("")  # turn on colours in the Windows console
_C = sys.stdout.isatty()
def _p(code): return lambda s: f"\x1b[{code}m{s}\x1b[0m" if _C else s
gray, red, green, yellow, blue, magenta, cyan, bold = (_p(c) for c in ("90", "31", "32", "33", "34", "35", "36", "1"))


def _line(icon: str, msg: str) -> None:
    print(f"{gray(time.strftime('%H:%M:%S'))}  {icon} {bold('SETUP'.ljust(9))} {msg}", flush=True)


def info(msg): _line(blue("•"), msg)
def ok(msg): _line(green("✔"), msg)


def stop(problem: str, fixes: list[str]) -> None:
    _line(red("✖"), problem)
    print(yellow("\n  How to fix it:"))
    for i, f in enumerate(fixes, 1):
        print(f"    {i}. {f}")
    print()
    sys.exit(1)


def run(cmd: list[str], quiet: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=quiet, text=True, encoding="utf-8", errors="replace")


def read_env() -> dict[str, str]:
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def is_haldi_server(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/health", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def main() -> None:
    print()
    print(bold(magenta("  Haldi backend (Python): local start")))
    print()

    # 1. Packages ----------------------------------------------------------
    info("Step 1/7: Checking Python packages...")
    if not VENV_PY.exists():
        info("No .venv folder yet. Creating it (first time only)...")
        if run([sys.executable, "-m", "venv", ".venv"]).returncode != 0:
            stop("Could not create the .venv folder", ["Make sure Python 3.12 or newer is installed: py --version"])
    if run([str(VENV_PY), "-c", "import fastapi, sqlalchemy, alembic, uvicorn, bcrypt, jwt, pg8000, multipart"]).returncode != 0:
        info("Installing packages from requirements.txt (first time takes a minute)...")
        r = run([str(VENV_PY), "-m", "pip", "install", "-q", "-r", "requirements.txt"], quiet=False)
        if r.returncode != 0:
            stop("Installing packages failed", ["Read the error above. Check your internet connection and try again."])
    ok("Python packages are installed")

    # 2. Settings file -----------------------------------------------------
    info("Step 2/7: Checking the .env settings file...")
    if not (ROOT / ".env").exists():
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        lines = [f"JWT_ACCESS_SECRET={secrets.token_hex(48)}" if l.startswith("JWT_ACCESS_SECRET=") else l
                 for l in example.splitlines()]
        (ROOT / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok("Created .env from .env.example with a new random login secret")
    else:
        ok(".env already exists")
    env = read_env()
    url = env.get("DATABASE_URL", "")
    if not url.startswith(("postgresql", "postgres://")):
        stop("DATABASE_URL in .env is not a PostgreSQL address", [
            "For Supabase: Supabase → your project → Connect → Session pooler → copy the URI, "
            "put your database password in it, and paste it as DATABASE_URL in .env.",
            "For a local database: DATABASE_URL=postgresql://haldi:haldi_pass@localhost:5432/haldi",
        ])
    db = urlparse(url.split("?", 1)[0])
    db_user, db_pass, db_name = unquote(db.username or ""), unquote(db.password or ""), db.path.lstrip("/")

    if db.hostname in ("localhost", "127.0.0.1"):
        # 3. Docker + PostgreSQL container ---------------------------------
        info("Step 3/7: Local database: checking Docker and the PostgreSQL container...")
        if run(["docker", "version", "--format", "{{.Server.Version}}"]).returncode != 0:
            stop("Docker isn't running", [
                "Open Docker Desktop from the Start menu.",
                'Wait until it says "Engine running" (bottom-left), then run: python local.py',
            ])
        state = run(["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER])
        if state.returncode != 0:
            info(f'No "{CONTAINER}" container yet. Creating it (first time only, may download ~150 MB)...')
            r = run(["docker", "run", "-d", "--quiet", "--name", CONTAINER, "-p", f"{db.port or 5432}:5432",
                     "-e", f"POSTGRES_USER={db_user}", "-e", f"POSTGRES_PASSWORD={db_pass}",
                     "-e", f"POSTGRES_DB={db_name}", "-v", "haldi-postgres-data:/var/lib/postgresql/data",
                     POSTGRES_IMAGE])
            if r.returncode != 0:
                print(r.stderr.strip()[-1000:])
                stop("Could not create the PostgreSQL container",
                     ["Check that port 5432 isn't used by another PostgreSQL on your computer."])
            ok(f'Created and started the "{CONTAINER}" container')
        elif state.stdout.strip() != "true":
            run(["docker", "start", CONTAINER])
            ok(f'Started the "{CONTAINER}" container')
        else:
            ok(f'PostgreSQL container "{CONTAINER}" is already running')

        # 4. Wait for PostgreSQL --------------------------------------------
        info("Step 4/7: Waiting for PostgreSQL to accept connections...")
        for _ in range(60):
            if run(["docker", "exec", CONTAINER, "pg_isready", "-U", db_user, "-d", db_name]).returncode == 0:
                break
            time.sleep(2)
        else:
            stop("PostgreSQL didn't become ready within 2 minutes", [f"See what it says: docker logs {CONTAINER}"])
        ok(f'Local PostgreSQL is ready (database "{db_name}")')
    else:
        where = "Supabase" if "supabase" in (db.hostname or "") else db.hostname
        ok(f"Step 3/7: Using {where} (online), so Docker isn't needed")
        # 4. Can we reach it? -------------------------------------------------
        info(f"Step 4/7: Checking that {where} answers...")
        r = run([str(VENV_PY), "-c",
                 "import sys\nfrom sqlalchemy import text\nfrom app.database import engine, explain_db_error\n"
                 "try:\n    c = engine.connect(); print(c.execute(text('show server_version')).scalar())\n"
                 "except Exception as e:\n    print(explain_db_error(e)); sys.exit(1)"])
        if r.returncode != 0:
            last = (r.stdout or r.stderr).strip().splitlines()[-1:] or ["(no message)"]
            stop(f"Can't connect to {where}. It said: {last[0][:300]}", [
                "Copy the connection string again: Supabase → your project → Connect → Session pooler.",
                "Replace [YOUR-PASSWORD] in it with your database password (no brackets).",
                "If the password has symbols like @ # / ? %, reset it in Supabase (Project Settings → "
                "Database) to one with only letters and numbers.",
                "Check the project isn't paused in the Supabase dashboard, and that you're online.",
            ])
        ok(f"{where} is reachable (PostgreSQL {r.stdout.strip()}, database \"{db_name}\")")

    # 5. Tables ------------------------------------------------------------
    info("Step 5/7: Creating/updating database tables (migrations)...")
    r = run([str(VENV_PY), "-m", "alembic", "upgrade", "head"])
    if r.returncode != 0:
        print(r.stderr[-2000:])
        stop("Migrations failed", ["Run it directly to see the full error: .venv\\Scripts\\python -m alembic upgrade head"])
    ok("Database tables are up to date")

    # 6. Admin account ---------------------------------------------------
    info("Step 6/7: Checking the first Admin account...")
    r = run([str(VENV_PY), "-m", "scripts.seed_admin"])
    if r.returncode != 0:
        stop("Could not create the Admin account", [(r.stderr or r.stdout).strip()[-500:]])
    ok(r.stdout.strip().splitlines()[-1])
    print(gray(f"           Admin login for testing: phone {env.get('SEED_ADMIN_PHONE')}, "
               "password from SEED_ADMIN_PASSWORD in .env"))

    # 7. Server ------------------------------------------------------------
    info("Step 7/7: Starting the server...")
    port = int(os.environ.get("PORT") or env.get("PORT", "4001"))  # a PORT set in the terminal wins
    if port_in_use(port):
        if is_haldi_server(port):
            ok(f"The Haldi server is ALREADY running on port {port}. Nothing to start.")
            print(f"\n  Open {cyan(f'http://localhost:{port}/docs')}")
            print(gray("  Its log lines appear in the terminal where it was started. "
                       "To restart it, press Ctrl+C there and run python local.py again.\n"))
            return
        stop(f"Port {port} is being used by a different program", [
            f"Change PORT in .env to another number, like {port + 1}, then run: python local.py"])

    # Ctrl+C reaches every program in this terminal window. This launcher ignores
    # it and simply waits, so the server can shut down cleanly and print its goodbye.
    # (On Windows, auto-restart also uses a Ctrl+C signal internally.)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    sys.exit(subprocess.call([str(VENV_PY), "run.py"]))


if __name__ == "__main__":
    main()
