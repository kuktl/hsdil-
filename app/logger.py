"""Prints clear, coloured lines in the terminal, e.g.

    17:42:05  ✔ AUTH      Login successful: Haldi Admin (ADMIN, user #1)
    17:42:05  → 200 POST /api/v1/auth/login  83 ms  [guest]

Rules for anyone adding logs:
  - NEVER log passwords, tokens or full request bodies.
  - Say what happened in plain words, then the ids needed to look it up.
"""

import os
import sys
from datetime import datetime, timedelta, timezone

# Windows terminals: make sure ✔ and ₹ print correctly, and turn on colours.
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
except Exception:
    pass
if os.name == "nt":
    os.system("")  # enables colour codes in the Windows console

_USE_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
IST = timezone(timedelta(hours=5, minutes=30))  # India time, no daylight saving


def _paint(code: str):
    return lambda s: f"\x1b[{code}m{s}\x1b[0m" if _USE_COLOR else s


gray, red, green, yellow = _paint("90"), _paint("31"), _paint("32"), _paint("33")
blue, magenta, cyan, bold = _paint("34"), _paint("35"), _paint("36"), _paint("1")

_ICONS = {"info": blue("•"), "success": green("✔"), "warn": yellow("!"), "error": red("✖")}


def _time() -> str:
    return datetime.now(IST).strftime("%H:%M:%S")


def _write(level: str, area: str, message: str) -> None:
    line = f"{gray(_time())}  {_ICONS[level]} {bold(area.ljust(9))} {message}"
    print(line, file=sys.stderr if level == "error" else sys.stdout, flush=True)


def mask_phone(phone: str | None) -> str:
    """Phone numbers are personal data: logs show only "98******10"."""
    return f"{phone[:2]}******{phone[-2:]}" if phone else "-"


class _Log:
    def info(self, area: str, message: str) -> None: _write("info", area, message)
    def success(self, area: str, message: str) -> None: _write("success", area, message)
    def warn(self, area: str, message: str) -> None: _write("warn", area, message)
    def error(self, area: str, message: str) -> None: _write("error", area, message)

    def plain(self, message: str = "") -> None:
        print(message, flush=True)

    def request(self, line: str) -> None:
        print(f"{gray(_time())}  {line}", flush=True)


log = _Log()
