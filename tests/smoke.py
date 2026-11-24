"""End-to-end API checks for auth, accounts, scratch cards and claims.

Requires a running server:  python -m tests.smoke
Uses random phone numbers, so it can be run repeatedly.
"""

import contextlib
import os
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
from dotenv import load_dotenv

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

load_dotenv()
BASE = os.getenv("SMOKE_BASE_URL", f"http://localhost:{os.getenv('PORT', '4001')}")
ADMIN_PHONE = os.environ["SEED_ADMIN_PHONE"]
ADMIN_PASSWORD = os.environ["SEED_ADMIN_PASSWORD"]

passed = failed = 0
client = httpx.Client(base_url=BASE, timeout=30)


class R:
    def __init__(self, res: httpx.Response):
        self.status = res.status_code
        self.body = res.json() if res.content else None

    def __repr__(self):
        return f"{self.status} {self.body}"


def call(method: str, path: str, body=None, token: str | None = None, raw: str | None = None) -> R:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if raw is not None:
        return R(client.request(method, path, content=raw, headers=headers))
    return R(client.request(method, path, json=body, headers=headers))


def check(name: str, condition: bool, info=None) -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  pass  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {info if info is not None else ''}")


def random_phone() -> str:
    return "9" + str(random.randint(100000000, 999999999))


def otp_login(phone: str, role: str | None = None, name: str | None = None) -> R:
    """Logs in the way the app does: send code, verify it (dev mode returns the code as
    devCode), and for a new number finish sign-up with role + name. Returns the final answer."""
    sent = call("POST", "/api/v1/auth/otp/send", {"phone": phone})
    if sent.status != 200:
        return sent
    r = call("POST", "/api/v1/auth/otp/verify", {"phone": phone, "code": sent.body["devCode"]})
    if r.status == 200 and r.body.get("isNewUser") and role:
        r = call(
            "POST",
            "/api/v1/auth/otp/complete-signup",
            {"signupToken": r.body["signupToken"], "role": role, "name": name or "Test User"},
        )
    return r


def main() -> int:
    print(f"Testing {BASE}\n")

    r = call("GET", "/health")
    check("health check responds", r.status == 200 and r.body["status"] == "ok", r)

    # ------------------------------------------------------------ OTP sign-up (customer)
    cust_phone = random_phone()
    r = call("POST", "/api/v1/auth/otp/send", {"phone": "12345"})
    check("OTP: a wrong phone number is rejected (400)", r.status == 400, r)

    r = call("POST", "/api/v1/auth/otp/send", {"phone": cust_phone})
    check(
        "OTP: code sent, valid 5 minutes, resend after 30 seconds, devCode in development",
        r.status == 200
        and r.body["expiresInSeconds"] == 300
        and r.body["resendAfterSeconds"] == 30
        and re.fullmatch(r"\d{6}", r.body.get("devCode", "")),
        r,
    )
    first_code = r.body["devCode"]

    r = call("POST", "/api/v1/auth/otp/send", {"phone": cust_phone})
    check(
        "OTP: asking again within 30 seconds is refused (429)",
        r.status == 429 and "wait" in r.body["error"]["message"],
        r,
    )

    wrong = "000000" if first_code != "000000" else "111111"
    r = call("POST", "/api/v1/auth/otp/verify", {"phone": cust_phone, "code": wrong})
    check(
        "OTP: wrong code says how many tries are left (400 on field 'code')",
        r.status == 400
        and r.body["error"]["details"][0]["field"] == "code"
        and "4 tries left" in r.body["error"]["message"],
        r,
    )

    r = call("POST", "/api/v1/auth/otp/verify", {"phone": cust_phone, "code": "12ab"})
    check("OTP: a code that isn't 6 digits is rejected (400)", r.status == 400, r)

    r = call("POST", "/api/v1/auth/otp/verify", {"phone": cust_phone, "code": first_code})
    check(
        "OTP: right code for a new number starts sign-up (isNewUser + signupToken)",
        r.status == 200 and r.body["isNewUser"] is True and r.body.get("signupToken") and "accessToken" not in r.body,
        r,
    )
    signup_token = r.body["signupToken"]

    r = call("POST", "/api/v1/auth/otp/verify", {"phone": cust_phone, "code": first_code})
    check("OTP: a code works only once (400)", r.status == 400, r)

    r = call("GET", "/api/v1/me", token=signup_token)
    check("OTP: the sign-up token can't be used as a login (401)", r.status == 401, r)

    r = call(
        "POST", "/api/v1/auth/otp/complete-signup", {"signupToken": signup_token, "role": "ADMIN", "name": "Hacker"}
    )
    check("OTP: nobody can sign up as Admin (400)", r.status == 400, r)

    r = call(
        "POST",
        "/api/v1/auth/otp/complete-signup",
        {"signupToken": "x" * 40, "role": "CUSTOMER", "name": "Priya Sharma"},
    )
    check("OTP: a fake sign-up token is refused (401)", r.status == 401, r)

    r = call(
        "POST",
        "/api/v1/auth/otp/complete-signup",
        {"signupToken": signup_token, "role": "CUSTOMER", "name": "Priya Sharma"},
    )
    check(
        "OTP: customer signs up with name and role (201)",
        r.status == 201 and r.body["user"]["role"] == "CUSTOMER" and r.body.get("accessToken"),
        r,
    )
    check("password hash is never returned", "passwordHash" not in r.body.get("user", {}), r.body)
    cust_token = r.body["accessToken"]

    r = call(
        "POST", "/api/v1/auth/otp/complete-signup", {"signupToken": signup_token, "role": "CUSTOMER", "name": "Copy"}
    )
    check("OTP: the same number can't sign up twice (409)", r.status == 409, r)

    r = otp_login(cust_phone)
    check(
        "OTP: an existing customer logs straight in (isNewUser false + tokens)",
        r.status == 200
        and r.body["isNewUser"] is False
        and r.body["user"]["phone"] == cust_phone
        and r.body.get("accessToken"),
        r,
    )

    p5 = random_phone()
    call("POST", "/api/v1/auth/otp/send", {"phone": p5})
    for _ in range(5):
        r = call("POST", "/api/v1/auth/otp/verify", {"phone": p5, "code": "999999"})
    check(
        "OTP: after 5 wrong tries the code stops working",
        r.status == 400 and "Too many wrong tries" in r.body["error"]["message"],
        r,
    )

    r = call("POST", "/api/v1/auth/login", {"phone": cust_phone, "password": "anything123"})
    check("customers can't use password login (401: they have no password)", r.status == 401, r)

    r = call("GET", "/api/v1/me", token=cust_token)
    check(
        "customer /me includes a DRAFT profile summary",
        r.status == 200
        and (r.body.get("profile") or {}).get("name") == "Priya Sharma"
        and r.body["profile"]["status"] == "DRAFT",
        r,
    )

    r = call("GET", "/api/v1/admin/mediators", token=cust_token)
    check("customer is blocked from admin routes (403)", r.status == 403, r)

    r = call("GET", "/api/v1/me")
    check("no token means not logged in (401)", r.status == 401, r)

    r = call("GET", "/api/v1/me", token="not.a.real.token")
    check("fake token is rejected (401)", r.status == 401, r)

    # ------------------------------------------------------------ Admin
    r = call("POST", "/api/v1/auth/login", {"phone": ADMIN_PHONE, "password": "wrong-password"})
    check("wrong password is rejected (401)", r.status == 401, r)

    r = call("POST", "/api/v1/auth/login", {"phone": ADMIN_PHONE, "password": ADMIN_PASSWORD})
    check("admin can log in", r.status == 200 and r.body["user"]["role"] == "ADMIN", r)
    admin_token = r.body["accessToken"]

    r = otp_login(ADMIN_PHONE)
    check("admins can't use OTP login (403: they use a password)", r.status == 403, r)

    med_phone = random_phone()
    r = call("POST", "/api/v1/admin/mediators", {"name": "Ravi Kumar", "phone": med_phone}, admin_token)
    check(
        "admin can create a mediator (no password needed)", r.status == 201 and r.body["user"]["role"] == "MEDIATOR", r
    )
    mediator_id = r.body["user"]["id"]

    r = call("GET", "/api/v1/admin/mediators?limit=100", token=admin_token)
    check(
        "admin sees mediator in list with wallet",
        r.status == 200 and any(m["id"] == mediator_id and m["walletBalance"] == "0.00" for m in r.body["data"]),
        r,
    )

    # ------------------------------------------------------------ Mediator
    r = otp_login(med_phone)
    check("mediator created by admin logs in with OTP", r.status == 200 and r.body["user"]["role"] == "MEDIATOR", r)
    med_refresh1 = r.body["refreshToken"]

    r = call("GET", "/api/v1/me", token=r.body["accessToken"])
    check(
        "mediator /me includes empty wallet",
        r.status == 200 and (r.body.get("wallet") or {}).get("balance") == "0.00",
        r,
    )

    # ------------------------------------------------------------ Session refresh and theft protection
    r = call("POST", "/api/v1/auth/refresh", {"refreshToken": med_refresh1})
    check("refresh gives a new pair of tokens", r.status == 200 and r.body["refreshToken"] != med_refresh1, r)
    med_refresh2 = r.body["refreshToken"]

    r = call("POST", "/api/v1/auth/refresh", {"refreshToken": med_refresh1})
    check("reusing an old refresh token is rejected", r.status == 401, r)

    r = call("POST", "/api/v1/auth/refresh", {"refreshToken": med_refresh2})
    check("reuse logs the user out everywhere", r.status == 401, r)

    # ------------------------------------------------------------ Logout
    r = otp_login(med_phone)
    med_refresh3 = r.body["refreshToken"]
    r = call("POST", "/api/v1/auth/logout", {"refreshToken": med_refresh3})
    check("logout works (204)", r.status == 204, r)
    r = call("POST", "/api/v1/auth/refresh", {"refreshToken": med_refresh3})
    check("refresh fails after logout", r.status == 401, r)

    # ------------------------------------------------------------ Block and unblock
    r = call("PATCH", f"/api/v1/admin/users/{mediator_id}/status", {"status": "BLOCKED"}, admin_token)
    check("admin can block a mediator", r.status == 200 and r.body["user"]["status"] == "BLOCKED", r)
    r = otp_login(med_phone)
    check("blocked mediator can't log in (403)", r.status == 403, r)
    call("PATCH", f"/api/v1/admin/users/{mediator_id}/status", {"status": "ACTIVE"}, admin_token)
    r = otp_login(med_phone)
    check("unblocked mediator can log in again", r.status == 200, r)
    med_token = r.body["accessToken"]

    # ------------------------------------------------------------ Coupons
    next_month = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    batch_body = {"name": "Diwali Offer", "value": 500, "price": 450, "discountPct": 25, "expiresAt": next_month}

    r = call("POST", "/api/v1/admin/batches", batch_body, cust_token)
    check("customer can't create batches (403)", r.status == 403, r)

    r = call(
        "POST",
        "/api/v1/admin/batches",
        {**batch_body, "discountPct": 50, "expiresAt": "2020-01-01T00:00:00Z"},
        admin_token,
    )
    check(
        "batch with 50% discount and past expiry is rejected (400)",
        r.status == 400 and len(r.body["error"]["details"]) == 2,
        r,
    )

    r = call("POST", "/api/v1/admin/batches", batch_body, admin_token)
    check(
        "admin can create a batch",
        r.status == 201 and r.body["batch"]["value"] == "500.00" and r.body["batch"]["counts"]["total"] == 0,
        r,
    )
    batch_id = r.body["batch"]["id"]

    r = call("POST", f"/api/v1/admin/batches/{batch_id}/generate", {"count": 50}, admin_token)
    check("admin can generate 50 coupons", r.status == 201 and r.body["batch"]["counts"]["created"] == 50, r)

    r = call("POST", "/api/v1/admin/batches/999999/generate", {"count": 5}, admin_token)
    check("generating for a missing batch gives 404", r.status == 404, r)

    r = call("GET", f"/api/v1/admin/coupons?batchId={batch_id}&limit=100", token=admin_token)
    codes = [c["code"] for c in r.body.get("data", [])]
    check(
        "codes look like HM-XXXXXXXX and are all different",
        len(codes) == 50 and all(re.fullmatch(r"HM-[A-HJKMNP-Z2-9]{8}", c) for c in codes) and len(set(codes)) == 50,
        codes[:3],
    )
    cards = sorted(c["cardNo"] for c in r.body.get("data", []))
    check(
        "every card has a printed card number, in order (B<batch>-00001 to -00050)",
        cards == [f"B{batch_id}-{n:05d}" for n in range(1, 51)],
        cards[:3],
    )

    # ------------------------------------------------------------ Printing
    r = call("POST", f"/api/v1/admin/batches/{batch_id}/printed", None, admin_token)
    check("can't mark printed before the print file was downloaded (409)", r.status == 409, r)

    res = client.get(f"/api/v1/admin/batches/{batch_id}/print-file", headers={"Authorization": f"Bearer {med_token}"})
    check("a mediator can't download the print file (403)", res.status_code == 403, res.status_code)

    res = client.get(f"/api/v1/admin/batches/{batch_id}/print-file", headers={"Authorization": f"Bearer {admin_token}"})
    lines = res.text.strip().splitlines()
    check(
        "admin downloads the print file: CSV with 50 cards (card number + secret code)",
        res.status_code == 200
        and "text/csv" in res.headers.get("content-type", "")
        and "attachment" in res.headers.get("content-disposition", "")
        and lines[0] == "card_no,secret_code,discount,valid_until,batch"
        and len(lines) == 51
        and lines[1].startswith(f"B{batch_id}-00001,HM-")
        and "25% OFF" in lines[1],
        lines[:2],
    )

    r = call("POST", f"/api/v1/admin/batches/{batch_id}/printed", None, admin_token)
    check(
        "admin confirms the printed cards arrived; the download was counted",
        r.status == 200
        and r.body["batch"]["printedAt"]
        and r.body["batch"]["exportCount"] == 1
        and r.body["batch"]["cardNumbers"] == f"B{batch_id}-00001 to B{batch_id}-00050",
        r,
    )

    r = call("POST", f"/api/v1/admin/batches/{batch_id}/assign", {"mediatorId": mediator_id, "count": 60}, admin_token)
    check("can't assign more coupons than exist (409)", r.status == 409, r)

    r = call("POST", f"/api/v1/admin/batches/{batch_id}/assign", {"mediatorId": 1, "count": 1}, admin_token)
    check("can't assign coupons to a non-mediator (404)", r.status == 404, r)

    r = call("POST", f"/api/v1/admin/batches/{batch_id}/assign", {"mediatorId": mediator_id, "count": 10}, admin_token)
    check(
        "admin can assign 10 coupons to a mediator",
        r.status == 200 and r.body["assigned"] == 10 and r.body["batch"]["counts"]["assigned"] == 10,
        r,
    )

    # Two assignments at the same moment, 30 each, with only 40 left: exactly one must win.
    def assign30():
        with httpx.Client(base_url=BASE, timeout=30) as c:
            return c.post(
                f"/api/v1/admin/batches/{batch_id}/assign",
                json={"mediatorId": mediator_id, "count": 30},
                headers={"Authorization": f"Bearer {admin_token}"},
            ).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(lambda _: assign30(), range(2)))
    r = call("GET", f"/api/v1/admin/batches/{batch_id}", token=admin_token)
    counts = r.body["batch"]["counts"]
    check(
        "simultaneous assigns never hand out the same coupon twice",
        statuses == [200, 409] and counts["assigned"] == 40 and counts["created"] == 10,
        {"statuses": statuses, "counts": counts},
    )

    r = call("GET", "/api/v1/mediator/coupons", token=cust_token)
    check("customer can't use mediator routes (403)", r.status == 403, r)

    r = call("GET", "/api/v1/mediator/coupons/summary", token=med_token)
    check(
        "mediator summary shows 40 available, none dispatched",
        r.status == 200 and r.body["summary"]["available"] == 40 and r.body["summary"]["dispatched"] == 0,
        r,
    )

    r = call("GET", "/api/v1/mediator/coupons?status=available&limit=5", token=med_token)
    check(
        "mediator lists available coupons",
        r.status == 200
        and r.body["total"] == 40
        and len(r.body["data"]) == 5
        and r.body["data"][0]["discountPct"] == 25,
        r,
    )
    coupon, coupon2 = r.body["data"][0], r.body["data"][1]
    check(
        "mediators see card numbers but NEVER the secret codes",
        all(c["code"] is None and c["cardNo"] for c in r.body["data"]),
        r.body["data"][:1],
    )

    r = call("GET", f"/api/v1/mediator/coupons?card={coupon['cardNo'].lower()}", token=med_token)
    check(
        "mediator looks up a card by its number (any case)",
        r.status == 200 and r.body["total"] == 1 and r.body["data"][0]["cardNo"] == coupon["cardNo"],
        r,
    )

    # In real life the customer reads the code after scratching; here we read it from the Admin side.
    def secret_code(card: str) -> str:
        return call("GET", f"/api/v1/admin/coupons?card={card}", token=admin_token).body["data"][0]["code"]

    coupon["code"] = secret_code(coupon["cardNo"])

    # ------------------------------------------------------------ Dispatch -> delivered -> claim
    friend_phone = random_phone()
    delivery = {
        "customerName": "Anita Rao",
        "customerPhone": friend_phone,
        "address": "12-3-45, Gandhi Nagar, Vijayawada 520003",
    }
    r = call("POST", f"/api/v1/mediator/cards/{coupon['cardNo']}/dispatch", {**delivery, "address": "short"}, med_token)
    check("dispatch needs a full address (400)", r.status == 400, r)

    r = call("POST", f"/api/v1/mediator/cards/{coupon['cardNo']}/delivered", None, med_token)
    check("can't mark delivered before it's dispatched (409)", r.status == 409, r)

    r = call("POST", f"/api/v1/mediator/cards/{coupon['cardNo']}/dispatch", delivery, med_token)
    check(
        "mediator dispatches a card: name, phone, address recorded, message for the customer",
        r.status == 200
        and r.body["coupon"]["status"] == "DISPATCHED"
        and r.body["coupon"]["deliveryAddress"]
        and "scratch it" in r.body["customerMessage"],
        r,
    )

    r = call("POST", f"/api/v1/mediator/cards/{coupon['cardNo']}/dispatch", delivery, med_token)
    check(
        "dispatching again to the same phone is safe (retry)",
        r.status == 200 and r.body["coupon"]["status"] == "DISPATCHED",
        r,
    )

    r = call(
        "POST",
        f"/api/v1/mediator/cards/{coupon['cardNo']}/dispatch",
        {**delivery, "customerPhone": random_phone()},
        med_token,
    )
    check("can't send one card to two customers (409)", r.status == 409, r)

    r = otp_login(random_phone(), "MEDIATOR", "Other Mediator")
    check("a mediator can sign up by themselves with OTP", r.status == 201 and r.body["user"]["role"] == "MEDIATOR", r)
    r = call("POST", f"/api/v1/mediator/cards/{coupon['cardNo']}/dispatch", delivery, r.body["accessToken"])
    check("a mediator can't dispatch another mediator's coupon (404)", r.status == 404, r)

    r = call("POST", "/api/v1/customer/coupons/claim", {"code": coupon["code"]}, cust_token)
    check(
        "customer can't claim a card that isn't delivered yet (409)",
        r.status == 409 and "isn't active yet" in r.body["error"]["message"],
        r,
    )

    r = call("POST", f"/api/v1/mediator/cards/{coupon['cardNo']}/delivered", None, med_token)
    check(
        "mediator marks it delivered after the customer confirms",
        r.status == 200 and r.body["coupon"]["status"] == "DELIVERED" and r.body["coupon"]["deliveredAt"],
        r,
    )

    r = call("POST", "/api/v1/customer/coupons/claim", {"code": "HM-ZZZZZZZZ"}, cust_token)
    check("a code that doesn't exist (404)", r.status == 404, r)

    r = call("POST", "/api/v1/customer/coupons/claim", {"code": "abc"}, cust_token)
    check("a badly typed code (400)", r.status == 400, r)

    r = call("POST", "/api/v1/customer/coupons/claim", {"code": coupon["code"]}, med_token)
    check("a mediator can't claim (403)", r.status == 403, r)

    typed = " " + coupon["code"][3:].lower() + " "  # what someone might type from the card
    r = call("POST", "/api/v1/customer/coupons/claim", {"code": typed}, cust_token)
    check(
        "customer claims it (typed in small letters, without HM-): 25% unlocked",
        r.status == 200
        and r.body["coupon"]["code"] == coupon["code"]
        and r.body["coupon"]["discountPct"] == 25
        and "25% off" in r.body["message"]
        and "value" not in r.body["coupon"],
        r,
    )

    r = call("POST", "/api/v1/customer/coupons/claim", {"code": coupon["code"]}, cust_token)
    check("claiming again (same customer) is safe (retry)", r.status == 200, r)

    other_cust = otp_login(random_phone(), "CUSTOMER", "Someone Else")
    r = call("POST", "/api/v1/customer/coupons/claim", {"code": coupon["code"]}, other_cust.body["accessToken"])
    check(
        "another customer can't use the same card (409)",
        r.status == 409 and "already been used" in r.body["error"]["message"],
        r,
    )

    r = call("GET", "/api/v1/customer/coupons", token=cust_token)
    check(
        "customer sees their claimed card",
        r.status == 200 and r.body["total"] == 1 and r.body["data"][0]["code"] == coupon["code"],
        r,
    )

    r = call("GET", "/api/v1/mediator/wallet", token=med_token)
    check(
        "the claim took the ₹500 value from the mediator's wallet (had ₹0, now owes ₹500)",
        r.status == 200 and r.body["wallet"]["balance"] == "-500.00" and r.body["wallet"]["owes"] == "500.00",
        r,
    )

    r = call(
        "POST",
        f"/api/v1/mediator/cards/{coupon2['cardNo']}/dispatch",
        {**delivery, "customerName": "Lakshmi Devi", "customerPhone": random_phone()},
        med_token,
    )
    r = call("GET", "/api/v1/mediator/coupons/summary", token=med_token)
    s = r.body["summary"]
    check(
        "mediator summary: 38 available, 1 dispatched, 0 delivered, 1 claimed",
        s["available"] == 38 and s["dispatched"] == 1 and s["delivered"] == 0 and s["claimed"] == 1,
        s,
    )

    r = call("GET", "/api/v1/mediator/customers", token=med_token)
    check(
        "mediator sees the customer they sent cards to",
        r.status == 200
        and any(
            c["phone"] == friend_phone
            and c["name"] == "Anita Rao"
            and c["couponsSent"] == 1
            and c["couponsClaimed"] == 1
            for c in r.body["data"]
        ),
        r,
    )

    r = call("GET", f"/api/v1/admin/coupons?status=CLAIMED&mediatorId={mediator_id}", token=admin_token)
    check(
        "admin can filter coupons by status and mediator",
        r.status == 200 and r.body["total"] == 1 and r.body["data"][0]["mediatorName"] == "Ravi Kumar",
        r,
    )

    r = call("GET", f"/api/v1/admin/coupons?code={coupon['code'][4:9].lower()}", token=admin_token)
    check(
        "admin can search by part of a code",
        r.status == 200 and any(c["id"] == coupon["id"] for c in r.body["data"]),
        r,
    )

    r = call("GET", "/api/v1/admin/batches", token=admin_token)
    check(
        "batch list shows status counts",
        r.status == 200
        and any(
            b["id"] == batch_id
            and b["counts"]["claimed"] == 1
            and b["counts"]["dispatched"] == 1
            and b["counts"]["assigned"] == 38
            for b in r.body["data"]
        ),
        r,
    )

    r = call("POST", f"/api/v1/admin/batches/{batch_id}/assign", {"mediatorId": mediator_id, "count": 1}, admin_token)
    check("mediator who owes gets no new coupons (409)", r.status == 409, r)

    # ------------------------------------------------------------ Hand over a pack by card range
    range_phone = random_phone()
    r = call("POST", "/api/v1/admin/mediators", {"name": "Pack Test Mediator", "phone": range_phone}, admin_token)
    pack_mediator = r.body["user"]["id"]
    r = call(
        "POST",
        f"/api/v1/admin/batches/{batch_id}/assign",
        {"mediatorId": pack_mediator, "fromCard": f"B{batch_id}-00041", "toCard": f"B{batch_id}-00045"},
        admin_token,
    )
    check(
        "admin hands over the exact pack B..-00041 to B..-00045 (5 cards)",
        r.status == 200
        and r.body["assigned"] == 5
        and r.body["firstCard"] == f"B{batch_id}-00041"
        and r.body["lastCard"] == f"B{batch_id}-00045",
        r,
    )
    r = call(
        "POST",
        f"/api/v1/admin/batches/{batch_id}/assign",
        {"mediatorId": pack_mediator, "fromCard": f"B{batch_id}-00045", "toCard": f"B{batch_id}-00046"},
        admin_token,
    )
    check(
        "a pack containing an already-given card is refused (409), nothing changes",
        r.status == 409 and f"B{batch_id}-00045" in r.body["error"]["message"],
        r,
    )
    r = call(
        "POST",
        f"/api/v1/admin/batches/{batch_id}/assign",
        {"mediatorId": pack_mediator, "fromCard": "B999999-00001", "toCard": "B999999-00002"},
        admin_token,
    )
    check("card numbers from another batch are refused (400)", r.status == 400, r)
    r = call(
        "POST",
        f"/api/v1/admin/batches/{batch_id}/assign",
        {"mediatorId": pack_mediator, "fromCard": f"B{batch_id}-00049", "toCard": f"B{batch_id}-00052"},
        admin_token,
    )
    check("cards that don't exist yet are refused (409)", r.status == 409, r)
    r = call(
        "POST",
        f"/api/v1/admin/batches/{batch_id}/assign",
        {"mediatorId": pack_mediator, "fromCard": f"B{batch_id}-00046", "count": 2},
        admin_token,
    )
    check("sending both a range and a count is refused (400)", r.status == 400, r)

    # ------------------------------------------------------------ Change password (Admins only)
    r = call("POST", "/api/v1/auth/change-password", {"currentPassword": "x", "newPassword": "newpass456"}, cust_token)
    check("an OTP account has no password to change (400)", r.status == 400, r)

    # A throwaway Admin, created directly in the database (Admins can't sign up through the API).
    from app.database import SessionLocal
    from app.modules.users.service import create_user

    pw_phone = random_phone()
    with SessionLocal() as db:
        create_user(db, role="ADMIN", name="Test Admin", phone=pw_phone, password="oldpass123")
    r = call("POST", "/api/v1/auth/login", {"phone": pw_phone, "password": "oldpass123"})
    pw_token = r.body["accessToken"]
    r = call("POST", "/api/v1/auth/login", {"phone": pw_phone, "password": "oldpass123"})
    other_phone_refresh = r.body["refreshToken"]  # the same person, logged in on a second phone

    r = call("POST", "/api/v1/auth/change-password", {"currentPassword": "oldpass123", "newPassword": "newpass456"})
    check("change password needs a login (401)", r.status == 401, r)

    r = call(
        "POST", "/api/v1/auth/change-password", {"currentPassword": "WRONG", "newPassword": "newpass456"}, pw_token
    )
    check(
        "wrong current password is refused on that field (400, not 401)",
        r.status == 400 and r.body["error"]["details"][0]["field"] == "currentPassword",
        r,
    )

    r = call(
        "POST", "/api/v1/auth/change-password", {"currentPassword": "oldpass123", "newPassword": "oldpass123"}, pw_token
    )
    check(
        "new password must be different (400)",
        r.status == 400 and r.body["error"]["details"][0]["field"] == "newPassword",
        r,
    )

    r = call(
        "POST", "/api/v1/auth/change-password", {"currentPassword": "oldpass123", "newPassword": "short"}, pw_token
    )
    check("new password follows the 8-character rule (400)", r.status == 400, r)

    r = call(
        "POST", "/api/v1/auth/change-password", {"currentPassword": "oldpass123", "newPassword": "newpass456"}, pw_token
    )
    check(
        "password changed: this phone gets fresh tokens",
        r.status == 200 and r.body.get("accessToken") and r.body.get("refreshToken"),
        r,
    )
    new_refresh = r.body.get("refreshToken")

    r = call("POST", "/api/v1/auth/refresh", {"refreshToken": other_phone_refresh})
    check("the other phone is logged out (its session stops working)", r.status == 401, r)

    r = call("POST", "/api/v1/auth/login", {"phone": pw_phone, "password": "oldpass123"})
    check("the old password no longer works", r.status == 401, r)

    r = call("POST", "/api/v1/auth/login", {"phone": pw_phone, "password": "newpass456"})
    check("the new password works", r.status == 200, r)

    r = call("POST", "/api/v1/auth/refresh", {"refreshToken": new_refresh})
    check("the new session from the change keeps working", r.status == 200, r)

    # Retire the throwaway Admin: blocked admins get no notifications, and the cleanup
    # script removes "Test Admin" accounts before launch.
    from sqlalchemy import update

    from app.models import User

    with SessionLocal() as db:
        db.execute(update(User).where(User.phone == pw_phone).values(status="BLOCKED"))
        db.commit()

    # ------------------------------------------------------------ Edge cases
    r = call("GET", "/api/v1/does-not-exist")
    check("unknown route gives 404", r.status == 404, r)
    r = call("POST", "/api/v1/auth/login", raw="{bad json")
    check("broken JSON gives 400", r.status == 400 and r.body["error"]["code"] == "BAD_JSON", r)

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except httpx.ConnectError:
        print("Could not reach the server. Is it running? (python local.py)")
        sys.exit(1)
