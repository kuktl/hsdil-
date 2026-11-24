"""Console logging with timestamps (IST), levels and colours.

Never log passwords, tokens, OTP codes or secret card codes; mask phone numbers.
"""

import contextlib
import os
import sys
from datetime import datetime, timedelta, timezone

with contextlib.suppress(Exception):
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
if os.name == "nt":
    os.system("")  # enable ANSI colours in the Windows console

_USE_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
IST = timezone(timedelta(hours=5, minutes=30))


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
    return f"{phone[:2]}******{phone[-2:]}" if phone else "-"


class _Log:
    def info(self, area: str, message: str) -> None:
        _write("info", area, message)

    def success(self, area: str, message: str) -> None:
        _write("success", area, message)

    def warn(self, area: str, message: str) -> None:
        _write("warn", area, message)

    def error(self, area: str, message: str) -> None:
        _write("error", area, message)

    def plain(self, message: str = "") -> None:
        print(message, flush=True)

    def request(self, line: str) -> None:
        print(f"{gray(_time())}  {line}", flush=True)


log = _Log()
