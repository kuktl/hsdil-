import httpx

from app.config import settings
from app.errors import AppError
from app.logger import bold, log, mask_phone, yellow

_MSG91_OTP_URL = "https://control.msg91.com/api/v5/otp"


class SmsError(AppError):
    def __init__(self) -> None:
        super().__init__(502, "SMS_FAILED", "We couldn't send the code right now. Please try again.")


def send_login_code(phone: str, code: str, expiry_minutes: int) -> None:
    if settings.OTP_PROVIDER == "console":
        log.info("OTP", f"Login code for {mask_phone(phone)}: {bold(yellow(code))}  (console provider, not sent)")
        return
    _send_msg91(phone, code, expiry_minutes)


def _send_msg91(phone: str, code: str, expiry_minutes: int) -> None:
    try:
        r = httpx.post(
            _MSG91_OTP_URL,
            timeout=15,
            headers={"authkey": settings.MSG91_AUTH_KEY},
            params={
                "template_id": settings.MSG91_TEMPLATE_ID,
                "mobile": f"91{phone}",
                "otp": code,
                "otp_expiry": expiry_minutes,
            },
            json={},
        )
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.error("OTP", f"MSG91 request failed for {mask_phone(phone)}: {type(e).__name__}")
        raise SmsError() from e

    if r.status_code >= 400 or body.get("type") != "success":
        log.error("OTP", f"MSG91 rejected the code for {mask_phone(phone)}: {body.get('message', r.status_code)}")
        raise SmsError()
