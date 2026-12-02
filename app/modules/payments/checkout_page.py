"""A small payment page the app opens in the phone's browser.

Razorpay's native SDK needs a custom app build; its web checkout works anywhere. The app asks
for a one-time link (POST /payments/{id}/checkout-link), opens it, and the page sends the
person back to the app (haldi://payment?...) when they finish or close it. The link carries a
short-lived token instead of the login token, so it can be opened outside the app.
"""

import html
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import CurrentUser, require_role
from app.errors import bad_request, not_found, unauthorized
from app.integrations import razorpay as gateway
from app.models import Payment, User
from app.modules.common import CamelModel
from app.modules.payments import core

LINK_MINUTES = 30
ALLOWED_RETURN = ("haldi://", "exp://", "http://localhost", "https://")
PURPOSE_TEXT = {"MEMBERSHIP": "Haldi membership", "COUPON_PACK": "Haldi coupon pack", "WALLET_TOPUP": "Wallet top-up"}


def _token(payment_id: int) -> str:
    exp = datetime.now(UTC) + timedelta(minutes=LINK_MINUTES)
    return jwt.encode({"pay": payment_id, "typ": "checkout", "exp": exp}, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def _read(token: str, payment_id: int) -> None:
    try:
        data = jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise unauthorized("This payment link has expired. Go back to the app and try again.") from None
    if data.get("typ") != "checkout" or data.get("pay") != payment_id:
        raise unauthorized("This payment link isn't valid")


class LinkIn(CamelModel):
    return_url: str = Field("haldi://payment", max_length=300, description="Where the page sends the person back to")


class LinkOut(CamelModel):
    url: str
    return_url: str


class CompleteIn(CamelModel):
    token: str = Field(min_length=20, max_length=1000)
    outcome: Literal["paid", "failed"] = "paid"
    order_id: str | None = Field(None, max_length=100)
    payment_id: str | None = Field(None, max_length=100)
    signature: str | None = Field(None, max_length=200)
    reason: str | None = Field(None, max_length=255)


class CompleteOut(CamelModel):
    status: str


router = APIRouter(prefix="/payments", tags=["Payments"])
payer_only = require_role("CUSTOMER", "MEDIATOR")


@router.post("/{id}/checkout-link", response_model=LinkOut, summary="A one-time link to pay in the browser")
def checkout_link(
    id: int, data: LinkIn, request: Request, me: CurrentUser = Depends(payer_only), db: Session = Depends(get_db)
):
    p = db.scalar(select(Payment).where(Payment.id == id, Payment.mediator_id == me.id))
    if p is None:
        raise not_found("Payment not found")
    if p.status != "CREATED":
        raise bad_request("This payment is already finished")
    if not data.return_url.startswith(ALLOWED_RETURN):
        raise bad_request("Unsupported return address")
    base = str(request.base_url).rstrip("/")
    query = urlencode({"t": _token(p.id), "r": data.return_url})
    return {"url": f"{base}/api/v1/payments/{p.id}/checkout?{query}", "return_url": data.return_url}


@router.get("/{id}/checkout", response_class=HTMLResponse, include_in_schema=False)
def checkout_page(id: int, t: str = Query(...), r: str = Query("haldi://payment"), db: Session = Depends(get_db)):
    _read(t, id)
    if not r.startswith(ALLOWED_RETURN):
        raise bad_request("Unsupported return address")
    p = db.get(Payment, id)
    user = db.get(User, p.mediator_id)
    config = {
        "paymentId": p.id,
        "token": t,
        "returnUrl": r,
        "provider": settings.PAYMENT_PROVIDER,
        "key": gateway.key_id(),
        "orderId": p.razorpay_order_id,
        "amountPaise": int(p.amount * 100),
        "title": PURPOSE_TEXT.get(p.purpose, "Haldi payment"),
        "name": user.name,
        "phone": "+91" + user.phone,
        "method": (p.method or "").lower(),
        "status": p.status,
        "nonce": secrets.token_hex(4),
    }
    safe = json.dumps(config).replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    page = _PAGE.replace("__CONFIG__", safe).replace("__AMOUNT__", html.escape(f"₹{p.amount:,.0f}"))
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.post("/{id}/checkout-complete", response_model=CompleteOut, include_in_schema=False)
def checkout_complete(id: int, data: CompleteIn, db: Session = Depends(get_db)):
    _read(data.token, id)
    p = db.get(Payment, id)
    if p is None:
        raise not_found("Payment not found")
    if data.outcome == "failed":
        return {"status": core.mark_failed(db, p.id, data.reason or "Payment was not completed").status}
    if settings.PAYMENT_PROVIDER == "fake":
        pay_id = "pay_fake_" + secrets.token_hex(7)
        return {"status": core.mark_paid(db, p.id, pay_id, via="checkout page").status}
    if not (data.order_id and data.payment_id and data.signature) or data.order_id != p.razorpay_order_id:
        raise bad_request("Payment details are missing")
    if not gateway.signature_ok(data.order_id, data.payment_id, data.signature):
        raise bad_request("This payment couldn't be confirmed. If money was taken, it will be confirmed automatically.")
    return {"status": core.mark_paid(db, p.id, data.payment_id, via="checkout page").status}


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Haldi payment</title>
<style>
 body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#EEECE7;color:#141414;
  display:flex;min-height:100vh;align-items:center;justify-content:center}
 .card{background:#fff;border-radius:24px;padding:28px;max-width:360px;width:calc(100% - 40px);text-align:center}
 h1{font-size:20px;margin:0 0 4px} .amt{font-size:34px;font-weight:700;margin:12px 0}
 p{color:#6B6760;font-size:14px;line-height:1.5}
 button{width:100%;height:52px;border:0;border-radius:999px;font-size:16px;font-weight:600;margin-top:10px;cursor:pointer}
 .pay{background:#F2B705;color:#141414} .alt{background:#F4F2EE;color:#141414}
</style></head>
<body><div class="card">
 <h1 id="title">Haldi payment</h1><div class="amt">__AMOUNT__</div>
 <p id="msg">Opening the secure payment window…</p>
 <div id="buttons"></div>
</div>
<script id="cfg" type="application/json">__CONFIG__</script>
<script>
 const c = JSON.parse(document.getElementById("cfg").textContent);
 document.getElementById("title").textContent = c.title;
 const msg = (t) => (document.getElementById("msg").textContent = t);
 const back = (status) => {
   const sep = c.returnUrl.includes("?") ? "&" : "?";
   location.href = c.returnUrl + sep + "paymentId=" + c.paymentId + "&status=" + status;
 };
 async function complete(body) {
   msg("Confirming your payment…");
   const res = await fetch(location.pathname.replace(/checkout$/, "checkout-complete"), {
     method: "POST", headers: {"Content-Type": "application/json"},
     body: JSON.stringify(Object.assign({token: c.token}, body)),
   });
   const data = await res.json().catch(() => ({}));
   back(res.ok ? (data.status === "PAID" ? "paid" : "failed") : "failed");
 }
 function buttons(list) {
   const box = document.getElementById("buttons"); box.innerHTML = "";
   for (const [label, cls, fn] of list) {
     const b = document.createElement("button");
     b.textContent = label; b.className = cls; b.onclick = fn; box.appendChild(b);
   }
 }
 if (c.status !== "CREATED") { back(c.status === "PAID" ? "paid" : "failed"); }
 else if (c.provider === "fake") {
   msg("Test mode: no real money is charged.");
   buttons([["Pay (test)", "pay", () => complete({outcome: "paid"})],
            ["Make it fail", "alt", () => complete({outcome: "failed", reason: "Bank declined the payment (test)"})],
            ["Cancel", "alt", () => complete({outcome: "failed", reason: "Payment was cancelled"})]]);
 } else {
   const s = document.createElement("script");
   s.src = "https://checkout.razorpay.com/v1/checkout.js";
   s.onload = () => {
     const rz = new Razorpay({
       key: c.key, order_id: c.orderId, amount: c.amountPaise, currency: "INR", name: "Haldi Matrimony",
       description: c.title, prefill: {name: c.name, contact: c.phone, method: c.method || undefined},
       theme: {color: "#F2B705"},
       handler: (r) => complete({outcome: "paid", orderId: r.razorpay_order_id, paymentId: r.razorpay_payment_id,
                                 signature: r.razorpay_signature}),
       modal: {ondismiss: () => complete({outcome: "failed", reason: "Payment was cancelled"})},
     });
     rz.on("payment.failed", (e) => msg((e.error && e.error.description) || "Payment failed. You can try again."));
     msg("Complete the payment in the Razorpay window.");
     buttons([["Pay now", "pay", () => rz.open()],
              ["Cancel", "alt", () => complete({outcome: "failed", reason: "Payment was cancelled"})]]);
     rz.open();
   };
   s.onerror = () => {
     msg("Couldn't reach Razorpay. Check your internet and try again.");
     buttons([["Back to the app", "alt", () => back("cancelled")]]);
   };
   document.head.appendChild(s);
 }
</script></body></html>"""
