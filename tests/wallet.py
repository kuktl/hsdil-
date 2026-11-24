"""Wallet ledger checks: credits, debits, idempotency, concurrency and the API views.

Requires a running server and database access:  python -m tests.wallet
"""

import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from decimal import Decimal

import httpx
from dotenv import load_dotenv
from sqlalchemy.exc import DBAPIError

from app.database import SessionLocal
from app.errors import AppError
from app.modules.users.service import create_user
from app.modules.wallet.service import credit_tx, debit_tx

load_dotenv()
BASE = os.getenv("SMOKE_BASE_URL", f"http://localhost:{os.getenv('PORT', '4001')}")
passed = failed = 0


def check(name: str, condition: bool, info=None) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  pass  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {info if info is not None else ''}")


def api(method: str, path: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = httpx.request(method, BASE + path, headers=headers, timeout=30)
    return r.status_code, (r.json() if r.content else None)


def login(phone: str, password: str) -> str:
    r = httpx.post(BASE + "/api/v1/auth/login", json={"phone": phone, "password": password}, timeout=30)
    return r.json()["accessToken"]


def otp_signup_customer() -> str:
    """A brand-new customer signs up with OTP; returns their access token."""
    phone = "9" + str(random.randint(100000000, 999999999))
    sent = httpx.post(BASE + "/api/v1/auth/otp/send", json={"phone": phone}, timeout=30).json()
    r = httpx.post(BASE + "/api/v1/auth/otp/verify", json={"phone": phone, "code": sent["devCode"]}, timeout=30).json()
    r = httpx.post(
        BASE + "/api/v1/auth/otp/complete-signup",
        json={"signupToken": r["signupToken"], "role": "CUSTOMER", "name": "Wallet Test Customer"},
        timeout=30,
    )
    return r.json()["accessToken"]


def otp_login(phone: str) -> str:
    """Mediators log in with OTP. In development the code comes back as devCode."""
    sent = httpx.post(BASE + "/api/v1/auth/otp/send", json={"phone": phone}, timeout=30).json()
    r = httpx.post(BASE + "/api/v1/auth/otp/verify", json={"phone": phone, "code": sent["devCode"]}, timeout=30)
    return r.json()["accessToken"]


def main() -> int:
    print(f"Testing wallet against {BASE}\n")
    phone = "9" + str(random.randint(100000000, 999999999))
    tag = random.randint(10000, 99999)  # keeps references unique between runs

    with SessionLocal() as db:
        mediator = create_user(db, role="MEDIATOR", name="Wallet Test Mediator", phone=phone)
    mid = mediator.id

    # ------------------------------------------------------------ money in and out
    with SessionLocal() as db:
        t = credit_tx(db, mid, Decimal("1000.00"), f"test-payment:{tag}", "Bought 10 coupons")
        db.commit()
    check("money in: ₹1000 credited, balance after is 1000", t.balance_after == Decimal("1000.00"), t.balance_after)

    with SessionLocal() as db:
        t = debit_tx(db, mid, Decimal("300.00"), f"test-claim:{tag}-1", "Coupon claimed")
        db.commit()
    check("money out: ₹300 deducted, balance after is 700", t.balance_after == Decimal("700.00"), t.balance_after)

    with SessionLocal() as db:
        try:
            debit_tx(db, mid, Decimal("5000.00"), f"test-claim:{tag}-big")
            db.commit()
            ok = False
        except AppError as e:
            db.rollback()
            ok = e.status == 409 and "Not enough wallet balance" in e.message
    check("can't deduct more than the balance (409), nothing changes", ok)

    # ------------------------------------------------------------ the same thing twice
    with SessionLocal() as db:
        again = credit_tx(db, mid, Decimal("1000.00"), f"test-payment:{tag}", "Bought 10 coupons")
        db.commit()
    check(
        "the same payment repeated doesn't add money twice",
        again.balance_after == Decimal("1000.00"),
        again.balance_after,
    )

    with SessionLocal() as db:
        try:
            credit_tx(db, mid, Decimal("50.00"), f"test-payment:{tag}")
            ok = False
        except AppError as e:
            db.rollback()
            ok = e.status == 409
    check("a reference can't be reused for a different amount (409)", ok)

    # ------------------------------------------------------------ 10 deductions at once
    # Balance is 700. Ten deductions of ₹100 arrive at the same moment: exactly 7 may pass.
    def deduct(i: int) -> str:
        with SessionLocal() as db:
            try:
                debit_tx(db, mid, Decimal("100.00"), f"test-claim:{tag}-race-{i}")
                db.commit()
                return "ok"
            except AppError:
                db.rollback()
                return "refused"

    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(deduct, range(10)))
    check(
        "10 deductions at once: exactly 7 pass, 3 refused, never below ₹0",
        results.count("ok") == 7 and results.count("refused") == 3,
        results,
    )

    # ------------------------------------------------------------ the database's own rules
    with SessionLocal() as db:
        from sqlalchemy import update

        from app.models import Wallet

        try:
            db.execute(update(Wallet).where(Wallet.kind == "COMPANY").values(balance=Wallet.balance - 10_000_000))
            db.commit()
            ok = False
        except DBAPIError as e:
            db.rollback()
            # 23514 is PostgreSQL's code for "a check rule was broken"
            details = e.orig.args[0] if e.orig is not None and e.orig.args else {}
            ok = isinstance(details, dict) and details.get("C") == "23514"
    check("the database itself refuses a negative COMPANY balance", ok)

    # ------------------------------------------------------------ what the URLs show
    med_token = otp_login(phone)
    admin_token = login(os.environ["SEED_ADMIN_PHONE"], os.environ["SEED_ADMIN_PASSWORD"])

    s, body = api("GET", "/api/v1/mediator/wallet", med_token)
    w = body["wallet"] if s == 200 else {}
    check(
        "mediator sees balance ₹0.00, in ₹1000.00, out ₹1000.00, 9 entries",
        s == 200
        and w["balance"] == "0.00"
        and w["totalCredited"] == "1000.00"
        and w["totalDebited"] == "1000.00"
        and w["transactions"] == 9,
        body,
    )

    s, body = api("GET", "/api/v1/mediator/wallet/transactions?limit=3", med_token)
    check(
        "statement is newest first, 3 per page, 9 in total",
        s == 200 and body["total"] == 9 and len(body["data"]) == 3 and body["data"][0]["id"] > body["data"][1]["id"],
        body,
    )

    s, body = api("GET", "/api/v1/mediator/wallet/transactions?type=CREDIT", med_token)
    check(
        "statement can show only money in",
        s == 200 and body["total"] == 1 and body["data"][0]["reference"] == f"test-payment:{tag}",
        body,
    )

    s, body = api("GET", "/api/v1/mediator/wallet/transactions?type=WRONG", med_token)
    check("an unknown type is rejected (400)", s == 400, body)

    s, body = api("GET", f"/api/v1/admin/mediators/{mid}/wallet", admin_token)
    check(
        "admin sees this mediator's wallet with their name",
        s == 200 and body["mediatorName"] == "Wallet Test Mediator" and body["wallet"]["balance"] == "0.00",
        body,
    )

    s, body = api("GET", f"/api/v1/admin/mediators/{mid}/wallet/transactions?type=DEBIT", admin_token)
    check("admin sees this mediator's money out (8 entries)", s == 200 and body["total"] == 8, body)

    s, body = api("GET", "/api/v1/admin/wallets/overview", admin_token)
    check(
        "admin overview shows the company balance and counts the mediator wallets",
        s == 200 and body["overview"]["mediatorWallets"] >= 1 and "companyBalance" in body["overview"],
        body,
    )

    s, body = api("GET", "/api/v1/admin/mediators/1/wallet", admin_token)
    check("asking for a non-mediator's wallet gives 404 (user #1 is the Admin)", s == 404, body)

    s, body = api("GET", "/api/v1/admin/wallets/overview", med_token)
    check("a mediator can't see the admin overview (403)", s == 403, body)

    s, body = api("GET", "/api/v1/mediator/wallet")
    check("no login, no wallet (401)", s == 401, body)

    wallet_v2(admin_token)

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


def post(path: str, body: dict, token: str):
    r = httpx.post(BASE + path, json=body, headers={"Authorization": f"Bearer {token}"}, timeout=60)
    return r.status_code, (r.json() if r.content else None)


def secret_code(card_no: str, admin: str) -> str:
    """What the customer reads after scratching (mediators can't see codes; Admin can)."""
    s, body = api("GET", f"/api/v1/admin/coupons?card={card_no}", admin)
    return body["data"][0]["code"]


def claim(med: str, cust: str, coupon: dict, admin: str) -> int:
    """The real flow: mediator dispatches the card, marks it delivered, customer claims it.
    Returns the claim's HTTP status."""
    post(
        f"/api/v1/mediator/cards/{coupon['cardNo']}/dispatch",
        {"customerName": "Test Customer", "customerPhone": "9876500001", "address": "1-2-3, Main Road, Guntur 522001"},
        med,
    )
    post(f"/api/v1/mediator/cards/{coupon['cardNo']}/delivered", {}, med)
    coupon["code"] = secret_code(coupon["cardNo"], admin)
    s, _ = post("/api/v1/customer/coupons/claim", {"code": coupon["code"]}, cust)
    return s


def wallet_v2(admin_token: str) -> None:
    """The agreed money model, end to end: deposit covers coupons, claims move money to the
    company, a mediator can go below 0 (owes) and then gets no new coupons, withdrawals."""
    from datetime import datetime, timedelta

    print("\n  -- Wallet v2: company wallet, claims, owing, withdrawals --")
    phone = "9" + str(random.randint(100000000, 999999999))
    s, body = post("/api/v1/admin/mediators", {"name": "Suresh Babu", "phone": phone}, admin_token)
    mid = body["user"]["id"]
    med = otp_login(phone)

    s, body = api("GET", "/api/v1/admin/wallet", admin_token)
    company_start = Decimal(body["wallet"]["balance"])

    # 5 coupons worth ₹1000 each -> the deposit should be ₹5000
    expires = (datetime.now(UTC) + timedelta(days=60)).isoformat()
    s, body = post(
        "/api/v1/admin/batches",
        {"name": "Wallet v2 test", "value": 1000, "price": 1000, "discountPct": 20, "expiresAt": expires},
        admin_token,
    )
    batch_id = body["batch"]["id"]
    post(f"/api/v1/admin/batches/{batch_id}/generate", {"count": 10}, admin_token)
    s, body = post(f"/api/v1/admin/batches/{batch_id}/assign", {"mediatorId": mid, "count": 5}, admin_token)
    check("admin gives 5 coupons (worth ₹1000 each) to a mediator with ₹0", s == 200 and body["assigned"] == 5, body)

    s, body = api("GET", "/api/v1/mediator/wallet", med)
    w = body["wallet"]
    check(
        "mediator sees: holds 5 coupons, needs ₹5000, short by ₹5000, nothing spare",
        w["couponsHeld"] == 5
        and w["requiredDeposit"] == "5000.00"
        and w["shortfall"] == "5000.00"
        and w["spare"] == "0.00"
        and "Add ₹5000.00" in w["message"],
        w,
    )

    s, body = post(
        f"/api/v1/admin/mediators/{mid}/wallet/deposits", {"amount": 3000, "note": "Cash at office"}, admin_token
    )
    check(
        "admin records a ₹3000 cash deposit -> balance ₹3000, short by ₹2000",
        s == 200 and body["wallet"]["balance"] == "3000.00" and body["wallet"]["shortfall"] == "2000.00",
        body,
    )

    s, body = api("GET", "/api/v1/admin/wallets/attention?limit=100", admin_token)
    row = next((r for r in body["data"] if r["mediatorId"] == mid), None)
    check(
        "admin's attention list shows this mediator, short by ₹2000",
        row is not None and row["shortfall"] == "2000.00" and row["owes"] == "0.00",
        row,
    )

    # ----- 4 cards dispatched, delivered and claimed. ₹4000 moves out, only ₹3000 was there -> owes ₹1000
    cust = otp_signup_customer()
    s, body = api("GET", "/api/v1/mediator/coupons?status=ASSIGNED&limit=5", med)
    coupons = body["data"]
    statuses = [claim(med, cust, c, admin_token) for c in coupons[:4]]
    check("4 cards dispatched, delivered and claimed by a customer", statuses == [200] * 4, statuses)
    s, body = api("GET", "/api/v1/mediator/wallet", med)
    w = body["wallet"]
    check(
        "4 claims: balance −₹1000, owes ₹1000, 1 coupon left needing ₹1000, can't get new coupons",
        w["balance"] == "-1000.00"
        and w["owes"] == "1000.00"
        and w["couponsHeld"] == 1
        and w["requiredDeposit"] == "1000.00"
        and w["canReceiveCoupons"] is False
        and "You owe" in w["message"],
        w,
    )

    s, body = api("GET", "/api/v1/admin/wallet", admin_token)
    check(
        "company wallet received exactly ₹4000 from the 4 claims",
        Decimal(body["wallet"]["balance"]) - company_start == Decimal("4000.00"),
        body,
    )

    s, _ = post("/api/v1/customer/coupons/claim", {"code": coupons[0]["code"]}, cust)  # a retried request
    s, body = api("GET", "/api/v1/mediator/wallet", med)
    check("the same claim twice doesn't move money twice", body["wallet"]["balance"] == "-1000.00", body)

    s, body = api("GET", "/api/v1/admin/wallet/transactions?type=CREDIT&limit=4", admin_token)
    check(
        "company statement shows the claims (reference claim:<coupon id>)",
        s == 200 and all(t["reference"].startswith("claim:") for t in body["data"]),
        body,
    )

    s, body = post(f"/api/v1/admin/batches/{batch_id}/assign", {"mediatorId": mid, "count": 1}, admin_token)
    check(
        "no new coupons while the mediator owes (409)", s == 409 and "owes ₹1000.00" in body["error"]["message"], body
    )

    s, body = api("GET", "/api/v1/admin/wallets/overview", admin_token)
    o = body["overview"]
    check(
        "admin overview counts owing mediators and money owed",
        s == 200 and o["mediatorsOwing"] >= 1 and Decimal(o["totalOwed"]) >= Decimal("1000.00"),
        o,
    )

    # ----- the mediator pays ₹6000 -> balance ₹5000, needs ₹1000, ₹4000 spare
    s, body = post(
        f"/api/v1/admin/mediators/{mid}/wallet/deposits", {"amount": 6000, "note": "UPI ref 4321"}, admin_token
    )
    w = body["wallet"]
    check(
        "₹6000 deposit clears the debt: balance ₹5000, ₹4000 spare, can get coupons again",
        w["balance"] == "5000.00" and w["spare"] == "4000.00" and w["owes"] == "0.00" and w["canReceiveCoupons"],
        w,
    )

    s, body = post("/api/v1/mediator/wallet/withdrawals", {"amount": 4500, "payTo": "suresh@upi"}, med)
    check(
        "mediator can't withdraw more than the spare ₹4000 (409)",
        s == 409 and "up to ₹4000.00" in body["error"]["message"],
        body,
    )

    s, body = post("/api/v1/mediator/wallet/withdrawals", {"amount": 1500, "payTo": "suresh@upi"}, med)
    check("mediator asks to withdraw ₹1500 -> PENDING", s == 201 and body["withdrawal"]["status"] == "PENDING", body)
    w1 = body["withdrawal"]["id"]
    s, body = api("GET", "/api/v1/mediator/wallet", med)
    check("the ₹1500 is held at once: balance ₹3500", body["wallet"]["balance"] == "3500.00", body)

    s, body = post(
        f"/api/v1/admin/withdrawals/{w1}/decision", {"decision": "REJECTED", "note": "Wrong UPI id"}, admin_token
    )
    check("admin rejects it -> REJECTED", s == 200 and body["withdrawal"]["status"] == "REJECTED", body)
    s, body = api("GET", "/api/v1/mediator/wallet", med)
    check("rejected money goes back: balance ₹5000 again", body["wallet"]["balance"] == "5000.00", body)

    s, body = post(f"/api/v1/admin/withdrawals/{w1}/decision", {"decision": "PAID", "note": "late"}, admin_token)
    check("a decided withdrawal can't be decided again (409)", s == 409, body)

    s, body = post("/api/v1/mediator/wallet/withdrawals", {"amount": 2000, "payTo": "suresh@upi"}, med)
    w2 = body["withdrawal"]["id"]
    s, body = api("GET", "/api/v1/admin/withdrawals?status=PENDING&limit=100", admin_token)
    check("admin sees the new request in PENDING withdrawals", any(x["id"] == w2 for x in body["data"]), body)
    s, body = post(
        f"/api/v1/admin/withdrawals/{w2}/decision", {"decision": "PAID", "note": "UPI ref 412345678901"}, admin_token
    )
    check("admin pays ₹2000 and marks it PAID", s == 200 and body["withdrawal"]["status"] == "PAID", body)
    s, body = api("GET", "/api/v1/mediator/wallet/withdrawals", med)
    check(
        "mediator sees both withdrawals (1 paid, 1 rejected)",
        s == 200 and body["total"] == 2 and {x["status"] for x in body["data"]} == {"PAID", "REJECTED"},
        body,
    )

    # ----- the company takes out its earnings
    s, body = api("GET", "/api/v1/admin/wallet", admin_token)
    company_now = Decimal(body["wallet"]["balance"])
    s, body = post(
        "/api/v1/admin/wallet/withdrawals", {"amount": str(company_now + 1), "payTo": "Haldi HDFC"}, admin_token
    )
    check("company can't withdraw more than it has (409)", s == 409, body)
    s, body = post(
        "/api/v1/admin/wallet/withdrawals", {"amount": 1000, "payTo": "Haldi HDFC", "note": "Test"}, admin_token
    )
    check(
        "admin withdraws ₹1000 of company earnings (PAID at once)",
        s == 201 and body["withdrawal"]["status"] == "PAID" and body["withdrawal"]["wallet"] == "COMPANY",
        body,
    )
    s, body = api("GET", "/api/v1/admin/wallet", admin_token)
    check(
        "company balance went down by ₹1000",
        company_now - Decimal(body["wallet"]["balance"]) == Decimal("1000.00"),
        body,
    )

    # ----- who may do what
    s, body = api("GET", "/api/v1/admin/wallet", med)
    check("a mediator can't see the company wallet (403)", s == 403, body)
    s, body = post(f"/api/v1/admin/mediators/{mid}/wallet/deposits", {"amount": 99999, "note": "free money"}, med)
    check("a mediator can't record deposits for themselves (403)", s == 403, body)
    s, body = post("/api/v1/mediator/wallet/withdrawals", {"amount": -5, "payTo": "x@upi"}, med)
    check("a negative withdrawal amount is rejected (400)", s == 400, body)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except httpx.ConnectError:
        print("Could not reach the server. Is it running? (python local.py)")
        sys.exit(1)
