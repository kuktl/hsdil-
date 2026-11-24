"""Razorpay orders and signature verification (PAYMENT_PROVIDER).

With "fake", no request leaves the server: orders get local ids and signatures are
computed with FAKE_SECRET, so the full flow can be exercised in development.
"""

import hashlib
import hmac
import secrets

import httpx

from app.config import settings
from app.errors import AppError

FAKE_SECRET = "fake-razorpay-secret-for-development-only"
_ORDERS_URL = "https://api.razorpay.com/v1/orders"


def key_id() -> str:
    return settings.RAZORPAY_KEY_ID if settings.PAYMENT_PROVIDER == "razorpay" else "rzp_test_fake"


def _key_secret() -> str:
    return settings.RAZORPAY_KEY_SECRET if settings.PAYMENT_PROVIDER == "razorpay" else FAKE_SECRET


def _webhook_secret() -> str:
    return settings.RAZORPAY_WEBHOOK_SECRET if settings.PAYMENT_PROVIDER == "razorpay" else FAKE_SECRET


def _hmac(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def create_order(amount_paise: int, receipt: str) -> str:
    if settings.PAYMENT_PROVIDER == "fake":
        return "order_fake_" + secrets.token_hex(7)
    try:
        r = httpx.post(
            _ORDERS_URL,
            timeout=20,
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            json={"amount": amount_paise, "currency": "INR", "receipt": receipt},
        )
        r.raise_for_status()
        return r.json()["id"]
    except (httpx.HTTPError, KeyError) as e:
        raise AppError(502, "PAYMENT_PROVIDER", "The payment service isn't answering. Please try again.") from e


def signature_ok(order_id: str, payment_id: str, signature: str) -> bool:
    """Checkout signature: HMAC-SHA256(key_secret, "order_id|payment_id")."""
    return hmac.compare_digest(_hmac(_key_secret(), f"{order_id}|{payment_id}".encode()), signature)


def webhook_ok(raw_body: bytes, signature: str) -> bool:
    return hmac.compare_digest(_hmac(_webhook_secret(), raw_body), signature or "")


def fake_signature(order_id: str, payment_id: str) -> str:
    return _hmac(FAKE_SECRET, f"{order_id}|{payment_id}".encode())
