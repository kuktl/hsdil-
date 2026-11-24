"""Delivers login codes (OTP) to phones.

Which company delivers them is set by OTP_PROVIDER in .env:
  console  Development only. Nothing is sent: the code is printed in the terminal.
  msg91    (coming) Sends by WhatsApp, falling back to SMS, once the MSG91 account,
           DLT registration and WhatsApp template are ready.

Swapping the provider means changing only this file; the rest of the app just
calls send_login_code(phone, code).
"""

from app.config import settings
from app.logger import bold, log, mask_phone, yellow


def send_login_code(phone: str, code: str) -> None:
    if settings.OTP_PROVIDER == "console":
        # The only place a code is ever printed, and only in development.
        log.info("OTP", f"Login code for {mask_phone(phone)}: {bold(yellow(code))}  "
                        "(development: printed here, not sent by SMS)")
        return
    raise RuntimeError(f"OTP provider {settings.OTP_PROVIDER!r} is not set up yet")
