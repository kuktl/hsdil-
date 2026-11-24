"""End-to-end checks: website leads, Razorpay top-ups (fake provider), notifications,
reminders, reports and CSV exports.

Requires a running server:  python -m tests.features
"""

import contextlib
import hashlib
import hmac
import json
import os
import random
import sys

import httpx
from dotenv import load_dotenv

from app.integrations.razorpay import FAKE_SECRET

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

load_dotenv()
BASE = os.getenv("SMOKE_BASE_URL", f"http://localhost:{os.getenv('PORT', '4001')}")
client = httpx.Client(base_url=BASE + "/api/v1", timeout=60)
passed = failed = 0


def check(name: str, ok: bool, info=None) -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  pass  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {info if info is not None else ''}")


def req(method: str, path: str, token: str | None = None, **kw):
    headers = kw.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = client.request(method, path, headers=headers, **kw)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r


def phone() -> str:
    return "9" + str(random.randint(100000000, 999999999))


def sign(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def otp_login(number: str, role: str | None = None, name: str = "Test") -> str:
    s, sent = req("POST", "/auth/otp/send", json={"phone": number})
    s, v = req("POST", "/auth/otp/verify", json={"phone": number, "code": sent["devCode"]})
    if v.get("isNewUser"):
        s, v = req(
            "POST", "/auth/otp/complete-signup", json={"signupToken": v["signupToken"], "role": role, "name": name}
        )
    return v["accessToken"]


def main() -> int:
    print(f"Testing features against {BASE}\n")
    s, d = req(
        "POST",
        "/auth/login",
        json={"phone": os.environ["SEED_ADMIN_PHONE"], "password": os.environ["SEED_ADMIN_PASSWORD"]},
    )
    admin = d["accessToken"]

    # ------------------------------------------------------------ the landing website
    print("  -- Landing website --")
    web_phone = phone()
    s, d = req("POST", "/auth/otp/send", json={"phone": "+91" + web_phone})
    check("the website's '+91…' number format is accepted", s == 200, d)
    s, d = req("POST", "/auth/otp/verify", json={"phone": "+91" + web_phone, "otp": d.get("devCode")})
    check("the website's 'otp' field name is accepted (the app uses 'code')", s == 200 and d.get("isNewUser"), d)
    r = client.options(
        "/auth/otp/send",
        headers={"Origin": "https://haldi-matrimony.vercel.app", "Access-Control-Request-Method": "POST"},
    )
    check(
        "the website's address is allowed to call the backend (CORS)",
        r.headers.get("access-control-allow-origin") == "https://haldi-matrimony.vercel.app",
        dict(r.headers),
    )

    lead_phone = phone()
    body = {
        "type": "callback",
        "name": "Lakshmi",
        "phone": "+91" + lead_phone,
        "for": "Daughter",
        "time": "Evening (4–8)",
        "page": "https://haldi-matrimony.vercel.app/",
        "at": "2026-11-24T10:00:00Z",
    }
    s, d = req("POST", "/leads", json=body)
    check("the website's 'Request a call' form is saved", s == 200 and d == {"ok": True}, d)
    req("POST", "/leads", json=body)
    s, d = req("GET", "/admin/leads", admin, params={"q": lead_phone})
    lead = d["data"][0] if d.get("data") else {}
    check(
        "pressing it twice the same day keeps one lead, with 'for' and 'time' understood",
        d.get("total") == 1
        and lead.get("lookingFor") == "Daughter"
        and lead.get("bestTime") == "Evening (4–8)"
        and lead.get("phone") == lead_phone,
        d,
    )
    s, d = req("PATCH", f"/admin/leads/{lead['id']}", admin, json={"status": "CONTACTED", "note": "Called, will visit"})
    check("Admin marks the lead CONTACTED with a note", s == 200 and d["status"] == "CONTACTED", d)
    s, d = req("POST", "/leads", json={"type": "app_notify", "phone": "12345"})
    check("a wrong number on the website is refused (400)", s == 400, d)

    # ------------------------------------------------------------ notifications
    print("  -- Notifications --")
    s, d = req("GET", "/me/notifications", admin, params={"unreadOnly": "true", "limit": 100})
    check(
        "Admins were told about the call-back request",
        s == 200 and any(n["kind"] == "LEAD_CALLBACK" and lead_phone in n["body"] for n in d["data"]),
        d,
    )

    med_phone = phone()
    s, d = req("POST", "/admin/mediators", admin, json={"name": "Topup Mediator", "phone": med_phone})
    mid = d["user"]["id"]
    med = otp_login(med_phone)
    s, _ = req("POST", "/me/devices", med, json={"token": "fcm-test-token-" + med_phone, "platform": "android"})
    check("a phone registers for push notifications (204)", s == 204, s)

    # ------------------------------------------------------------ online top-ups
    print("  -- Online wallet top-ups (Razorpay, fake mode) --")
    s, d = req("POST", "/mediator/wallet/topups", med, json={"amount": 50})
    check("a top-up under ₹100 is refused (400)", s == 400, d)
    s, order = req("POST", "/mediator/wallet/topups", med, json={"amount": 2500})
    check(
        "starting a ₹2500 top-up gives an order for Razorpay's screen (amount in paise)",
        s == 201
        and order["orderId"].startswith("order_fake_")
        and order["amountPaise"] == 250000
        and order["provider"] == "fake",
        order,
    )
    s, d = req(
        "POST",
        "/mediator/wallet/topups/verify",
        med,
        json={"orderId": order["orderId"], "paymentId": "pay_forged123", "signature": "0" * 64},
    )
    check("a forged payment confirmation is refused (400) and nothing is credited", s == 400, d)
    pay_id = "pay_test_" + med_phone
    good = {
        "orderId": order["orderId"],
        "paymentId": pay_id,
        "signature": sign(FAKE_SECRET, f"{order['orderId']}|{pay_id}".encode()),
    }
    s, d = req("POST", "/mediator/wallet/topups/verify", med, json=good)
    check(
        "a genuine confirmation credits the wallet: ₹2500",
        s == 200 and d["walletBalance"] == "2500.00" and d["payment"]["status"] == "PAID",
        d,
    )
    s, d = req("POST", "/mediator/wallet/topups/verify", med, json=good)
    check("the same confirmation again doesn't credit twice", s == 200 and d["walletBalance"] == "2500.00", d)

    s, order2 = req("POST", "/mediator/wallet/topups", med, json={"amount": 1000})
    event = json.dumps(
        {
            "event": "payment.captured",
            "payload": {
                "payment": {"entity": {"id": "pay_hook_" + med_phone, "order_id": order2["orderId"], "amount": 100000}}
            },
        }
    ).encode()
    s, d = req("POST", "/payments/razorpay/webhook", content=event, headers={"X-Razorpay-Signature": "bad"})
    check("a webhook call with a wrong signature is refused (400)", s == 400, d)
    s, d = req(
        "POST",
        "/payments/razorpay/webhook",
        content=event,
        headers={"X-Razorpay-Signature": sign(FAKE_SECRET, event), "Content-Type": "application/json"},
    )
    s2, w = req("GET", "/mediator/wallet", med)
    check(
        "Razorpay's webhook alone (app closed) still credits: ₹3500",
        s == 200 and w["wallet"]["balance"] == "3500.00",
        w,
    )

    s, order3 = req("POST", "/mediator/wallet/topups", med, json={"amount": 500})
    s, d = req("POST", f"/mediator/wallet/topups/{order3['paymentId']}/fake-pay", med)
    check("development shortcut 'fake-pay' works too: ₹4000", s == 200 and d["walletBalance"] == "4000.00", d)

    s, d = req("GET", "/mediator/wallet/topups", med)
    check(
        "the mediator sees 3 top-ups, all PAID",
        s == 200 and d["total"] == 3 and all(p["status"] == "PAID" for p in d["data"]),
        d,
    )
    s, d = req("GET", "/admin/payments", admin, params={"mediatorId": mid})
    check(
        "Admin sees them with the mediator's name",
        s == 200 and d["total"] == 3 and d["data"][0]["mediatorName"] == "Topup Mediator",
        d,
    )
    s, d = req("GET", "/me/notifications", med)
    check(
        "the mediator was notified of each top-up (unread badge = 3)",
        s == 200 and d["unread"] == 3 and all(n["kind"] == "WALLET_TOPUP" for n in d["data"]),
        d,
    )
    s, d = req("POST", "/me/notifications/read", med, json={"ids": []})
    s2, d2 = req("GET", "/me/notifications", med)
    check("'mark all as read' clears the badge", s == 200 and d["marked"] == 3 and d2["unread"] == 0, (d, d2))

    # ------------------------------------------------------------ reminders
    s, d = req("POST", "/admin/wallets/reminders", admin)
    check("Admin sends deposit reminders to mediators who are short or owe", s == 200 and d["reminded"] >= 0, d)

    # ------------------------------------------------------------ reports
    print("  -- Reports and exports --")
    s, d = req("GET", "/admin/reports/overview", admin)
    check(
        "dashboard overview: people, profiles, cards, money, leads",
        s == 200
        and {"users", "profiles", "cards", "money", "leads"} <= set(d)
        and d["users"]["mediators"] >= 1
        and float(d["money"]["onlineTopupsAmount"]) >= 4000,
        d,
    )
    s, d = req("GET", "/admin/reports/monthly", admin, params={"months": 3})
    check(
        "monthly report: 3 months, this month last, with this run's top-ups",
        s == 200 and len(d["months"]) == 3 and float(d["months"][-1]["onlineTopupsAmount"]) >= 4000,
        d,
    )
    s, d = req("GET", "/admin/reports/mediators", admin, params={"limit": 100})
    me_row = next((r for r in d.get("data", []) if r["mediatorId"] == mid), None)
    check(
        "mediator report includes this mediator with their wallet",
        s == 200 and me_row and float(me_row["walletBalance"]) == 4000,
        me_row,
    )
    for what in ("profiles", "mediators", "coupons", "wallet-transactions", "payments", "leads"):
        r = client.get(f"/admin/exports/{what}", headers={"Authorization": f"Bearer {admin}"})
        ok = r.status_code == 200 and "text/csv" in r.headers.get("content-type", "") and r.text.startswith("﻿")
        if what == "coupons":
            ok = ok and "secret" not in r.text.splitlines()[0] and "HM-" not in r.text
        check(
            f"CSV export '{what}' downloads (Excel-ready)" + (" without secret codes" if what == "coupons" else ""),
            ok,
            r.status_code,
        )
    s, _ = req("GET", "/admin/reports/overview", med)
    check("a mediator can't see reports (403)", s == 403, s)

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except httpx.ConnectError:
        print("Could not reach the server. Is it running? (python local.py)")
        sys.exit(1)
