"""Talks to Razorpay (online payments: UPI, cards, netbanking).

PAYMENT_PROVIDER in .env:
  fake      Development and testing: no money moves and Razorpay isn't contacted. Orders
            get ids like "order_fake_…" and are "paid" with a test signature.
  razorpay  Real Razorpay: needs RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET (Dashboard → Settings
            → API Keys; test keys start with rzp_test_) and RAZORPAY_WEBHOOK_SECRET.

How a payment works (Razorpay's standard flow):
  1. Backend creates an ORDER for the amount (never trust an amount from the app).
  2. The app opens Razorpay's payment screen with that order; the person pays.
  3. Razorpay gives the app (order_id, payment_id, signature). The app sends them here.
  4. Backend checks the signature: HMAC-SHA256(key_secret, "order_id|payment_id"). Only
     Razorpay and we know the secret, so a valid signature proves the payment is real.
  5. Razorpay also calls our webhook; that's the backup if the app closes before step 3.
"""

import hashlib
import hmac
import secrets

import httpx

from app.config import settings
from app.errors import AppError

FAKE_SECRET = "fake-razorpay-secret-for-development-only"


def key_id() -> str:
    """Public key the app needs to open Razorpay's payment screen."""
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
        r = httpx.post("https://api.razorpay.com/v1/orders", timeout=20,
                       auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                       json={"amount": amount_paise, "currency": "INR", "receipt": receipt})
        r.raise_for_status()
        return r.json()["id"]
    except (httpx.HTTPError, KeyError) as e:
        raise AppError(502, "PAYMENT_PROVIDER", "The payment service isn't answering. Please try again.") from e


def signature_ok(order_id: str, payment_id: str, signature: str) -> bool:
    return hmac.compare_digest(_hmac(_key_secret(), f"{order_id}|{payment_id}".encode()), signature)


def webhook_ok(raw_body: bytes, signature: str) -> bool:
    return hmac.compare_digest(_hmac(_webhook_secret(), raw_body), signature or "")


def fake_signature(order_id: str, payment_id: str) -> str:
    """Development only: the signature Razorpay WOULD send, so tests can 'pay'."""
    return _hmac(FAKE_SECRET, f"{order_id}|{payment_id}".encode())
