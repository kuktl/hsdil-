"""OTP delivery (OTP_PROVIDER). "console" logs the code instead of sending it."""

from app.config import settings
from app.logger import bold, log, mask_phone, yellow


def send_login_code(phone: str, code: str) -> None:
    if settings.OTP_PROVIDER == "console":
        log.info("OTP", f"Login code for {mask_phone(phone)}: {bold(yellow(code))}  (console provider, not sent)")
        return
    raise RuntimeError(f"OTP provider {settings.OTP_PROVIDER!r} is not configured")
