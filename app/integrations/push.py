"""Push notifications (PUSH_PROVIDER). "console" logs the message instead of sending it."""

from app.config import settings
from app.logger import gray, log


def send(user_id: int, tokens: list[str], title: str, body: str) -> None:
    if settings.PUSH_PROVIDER == "console":
        target = f"{len(tokens)} device(s)" if tokens else "no devices"
        log.info("PUSH", f"To user #{user_id} ({target}): {title}  {gray('· ' + body)}")
        return
    raise RuntimeError(f"Push provider {settings.PUSH_PROVIDER!r} is not configured")
