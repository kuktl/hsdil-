"""End-to-end checks for the app-store basics and the website: deleting an account, the
reviewer login, the privacy/terms/delete/membership pages, and paying with a printed coupon
on the website.

Requires a running server:  python -m tests.account
"""

import contextlib
import os
import random
import sys

import httpx
from dotenv import load_dotenv
from sqlalchemy import delete, select

from app.config import settings
from app.database import SessionLocal
from app.integrations import storage
from app.models import CustomerProfile, OtpCode, PartnerCoupon, ProfilePhoto, User
from app.modules.auth import otp
from tests import cleanup

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

load_dotenv()
BASE = os.getenv("SMOKE_BASE_URL", f"http://localhost:{os.getenv('PORT', '4001')}")
client = httpx.Client(base_url=BASE + "/api/v1", timeout=60)
web = httpx.Client(base_url=BASE, timeout=60)
PNG = b"\x89PNG\r\n\x1a\n"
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
    if r.status_code == 204:
        return 204, {}
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r


def phone() -> str:
    return "9" + str(random.randint(100000000, 999999999))


def login(number: str, role: str = "CUSTOMER", name: str = "Test") -> dict:
    s, sent = req("POST", "/auth/otp/send", json={"phone": number})
    s, v = req("POST", "/auth/otp/verify", json={"phone": number, "code": sent["devCode"]})
    if v.get("isNewUser"):
        s, v = req(
            "POST", "/auth/otp/complete-signup", json={"signupToken": v["signupToken"], "role": role, "name": name}
        )
    return v


def mediator_with_cards(admin: str, name: str, count: int) -> tuple[str, int, list[dict]]:
    number = phone()
    s, d = req("POST", "/admin/mediators", admin, json={"name": name, "phone": number})
    med_id = d["user"]["id"]
    med = login(number)["accessToken"]
    s, b = req("POST", "/admin/coupon-batches", admin, json={"mediatorId": med_id, "planCode": "GOLD", "count": count})
    s, sheet = req("GET", f"/admin/coupon-batches/{b['id']}", admin)
    return med, med_id, sheet["coupons"]


def main() -> int:
    print(f"Testing account deletion and the website against {BASE}\n")
    admin_phone, admin_password = cleanup.test_admin()
    s, d = req("POST", "/auth/login", json={"phone": admin_phone, "password": admin_password})
    admin = d["accessToken"]

    print("  -- Web pages --")
    for path, text in (
        ("/legal/privacy", "Privacy policy"),
        ("/legal/terms", "Terms of use"),
        ("/legal/refunds", "Refund and cancellation policy"),
        ("/contact", "Contact us"),
        ("/account/delete", "Delete your Haldi account"),
        ("/membership", "Coupon code"),
    ):
        r = web.get(path)
        check(f"{path} opens", r.status_code == 200 and text in r.text, r.status_code)
    r = web.get("/legal/privacy")
    check(
        "pages can't be framed and are marked as drafts",
        "frame-ancestors 'none'" in r.headers.get("content-security-policy", "") and "Draft for review" in r.text,
    )

    print("  -- Deleting a customer account --")
    number = phone()
    v = login(number, "CUSTOMER", "Delete Me")
    cust, cust_refresh, cust_id = v["accessToken"], v["refreshToken"], v["user"]["id"]
    s, d = req("POST", "/me/profile/photos", cust, files={"file": ("p.png", PNG + os.urandom(500), "image/png")})
    check("profile photo uploaded", s == 201, d)
    key = None
    with SessionLocal() as db:
        prof = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == cust_id))
        if prof and s == 201:
            key = db.scalar(select(ProfilePhoto.storage_key).where(ProfilePhoto.profile_id == prof.id))
    check("photo file is stored", key is not None and storage.exists(key), key)

    s, d = req("GET", "/me/deletion", cust)
    check("a customer can delete at any time", s == 200 and d == {"canDelete": True, "reasons": []}, d)
    s, d = req("DELETE", "/me", cust)
    check("DELETE /me works (204)", s == 204, d)
    s, d = req("POST", "/auth/refresh", json={"refreshToken": cust_refresh})
    check("logged out everywhere: refresh refused", s == 401, d)
    with SessionLocal() as db:
        u = db.get(User, cust_id)
        prof = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == cust_id))
    check(
        "user row kept but anonymised",
        u.name == "Deleted user" and u.phone == f"D{cust_id}" and u.deleted_at is not None and u.status == "BLOCKED",
        (u.name, u.phone),
    )
    check("matrimony profile erased", prof is None)
    check("photo file deleted", key is not None and not storage.exists(key), key)
    s, d = req("DELETE", "/me", cust)
    check("deleting twice is harmless", s == 204, d)
    v = login(number, "CUSTOMER", "Back Again")
    check("same number can sign up again as a new account", v.get("user", {}).get("id") not in (None, cust_id), v)

    print("  -- Mediator: can't delete while owed money --")
    med_a, med_a_id, cards_a = mediator_with_cards(admin, "Owed Mediator", 2)
    fam = login(phone(), "CUSTOMER", "Family One")["accessToken"]
    s, co = req("POST", "/me/membership/checkout", fam, json={"planCode": "GOLD", "couponCode": cards_a[0]["code"]})
    req("POST", f"/payments/{co['order']['paymentId']}/fake-pay", fam)
    print("  -- Invoice page --")
    s, inv = req("GET", "/me/membership/invoices", fam)
    check(
        "the paid order is in my invoices, numbered",
        s == 200 and inv["data"][0]["invoiceNumber"].startswith("HM-"),
        inv,
    )
    mid = inv["data"][0]["membershipId"]
    s, link = req("POST", f"/me/membership/invoices/{mid}/link", fam)
    check("the app gets a 5-minute invoice link", s == 200 and "?t=" in link.get("url", ""), link)
    page = httpx.get(link["url"], timeout=60)
    check(
        "...which opens as a printable page with the total",
        page.status_code == 200 and "Tax invoice" in page.text and "Save as PDF" in page.text,
        page.status_code,
    )
    s, _ = req("POST", f"/me/membership/invoices/{mid}/link", login(phone())["accessToken"])
    check("someone else can't get my invoice (404)", s == 404, s)
    s, alink = req("POST", f"/admin/memberships/{mid}/invoice/link", admin)
    check("admin can open any invoice", s == 200 and httpx.get(alink["url"], timeout=60).status_code == 200, alink)
    forged = httpx.get(link["url"].split("?t=")[0] + "?t=forged", timeout=60)
    check("a forged invoice link is refused (401)", forged.status_code == 401, forged.status_code)

    s, d = req("GET", "/me/deletion", med_a)
    check("earnings waiting: can't delete yet, with the reason", s == 200 and not d["canDelete"] and d["reasons"], d)
    s, d = req("DELETE", "/me", med_a)
    check("DELETE /me refused (409) with the reason", s == 409 and "payout" in d["error"]["message"], d)

    print("  -- Mediator: deleting voids cards still in hand --")
    med_b, med_b_id, cards_b = mediator_with_cards(admin, "Leaving Mediator", 2)
    sold, unsold = cards_b
    sale = {"name": "Family Two", "phone": "9848011122", "price": 500, "via": "WHATSAPP"}
    s, d = req("POST", f"/partner/coupons/{sold['id']}/sell", med_b, json=sale)
    check("one card given to a family", s == 200, d)
    s, d = req("DELETE", "/me", med_b)
    check("mediator with nothing owed can delete", s == 204, d)
    fam2 = login(phone(), "CUSTOMER", "Family Two")["accessToken"]
    s, d = req("POST", "/me/membership/quote", fam2, json={"planCode": "GOLD", "couponCode": unsold["code"]})
    check("a card still in the mediator's hand no longer works", s == 400, d)
    s, d = req("POST", "/me/membership/quote", fam2, json={"planCode": "GOLD", "couponCode": sold["code"]})
    check("a card already given to a family still works", s == 200 and d["discount"] == "1500.00", d)
    with SessionLocal() as db:
        unsold_row = db.get(PartnerCoupon, unsold["id"])
    check("...the unused card is expired, not removed", unsold_row is not None and unsold_row.status == "AVAILABLE")

    print("  -- Admin accounts --")
    s, d = req("DELETE", "/me", admin)
    check("an admin can't delete their account here (403)", s == 403, d)

    print("  -- Adding and removing admins from the dashboard --")
    staff_phone = phone()
    body = {"name": "Test Admin", "phone": staff_phone, "password": "FirstPass2026"}
    s, d = req("POST", "/admin/admins", admin, json={**body, "password": "short"})
    check("password under 8 characters is refused", s == 400, d)
    s, d = req("POST", "/admin/admins", admin, json=body)
    staff_id = d.get("user", {}).get("id")
    check("admin adds a new admin", s == 201 and d["user"]["role"] == "ADMIN", d)
    s, d = req("POST", "/admin/admins", admin, json=body)
    check("same phone twice is refused (409)", s == 409, d)
    s, d = req("GET", "/admin/admins", admin)
    check("new admin is in the admin list", s == 200 and staff_id in {a["id"] for a in d["data"]}, d)
    s, d = req("POST", "/auth/login", json={"phone": staff_phone, "password": "FirstPass2026"})
    staff = d.get("accessToken")
    check("new admin can log in", s == 200 and staff, d)
    s, d = req(
        "POST",
        "/auth/change-password",
        staff,
        json={"currentPassword": "FirstPass2026", "newPassword": "MyOwnPass2026"},
    )
    staff = d.get("accessToken", staff)
    check("new admin changes the password", s == 200, d)
    s, d = req("POST", "/auth/login", json={"phone": staff_phone, "password": "FirstPass2026"})
    check("...the old password no longer works", s == 401, d)
    s, d = req("GET", "/admin/admins", login(phone())["accessToken"])
    check("a customer can't see the admin list", s == 403, d)
    s, d = req("PATCH", f"/admin/admins/{staff_id}/status", staff, json={"status": "BLOCKED"})
    check("can't remove your own access", s == 400, d)
    s, d = req("PATCH", f"/admin/admins/{staff_id}/status", admin, json={"status": "BLOCKED"})
    check("admin removes the new admin's access", s == 200 and d["user"]["status"] == "BLOCKED", d)
    s, d = req("GET", "/admin/admins", staff)
    check("...and they are logged out", s in (401, 403), d)
    s, d = req("POST", "/auth/login", json={"phone": staff_phone, "password": "MyOwnPass2026"})
    check("...and can't log in again", s == 403, d)

    print("  -- Admin deletes someone's account from the dashboard --")
    gone = login(phone(), "CUSTOMER", "Deleted By Admin")
    gone_id = gone["user"]["id"]
    s, d = req("DELETE", f"/admin/users/{gone_id}", gone["accessToken"])
    check("a customer can't use the admin delete (403)", s == 403, d)
    s, d = req("DELETE", f"/admin/users/{gone_id}", admin)
    check("admin deletes a customer's account (204)", s == 204, d)
    s, d = req("POST", "/auth/refresh", json={"refreshToken": gone["refreshToken"]})
    check("...their app is logged out everywhere", s == 401, d)
    s, d = req("DELETE", f"/admin/users/{gone_id}", admin)
    check("...deleting again says not found (404)", s == 404, d)
    s, d = req("DELETE", f"/admin/users/{med_a_id}", admin)
    check(
        "admin can't delete a mediator Haldi still owes (409)", s == 409 and "Owed Mediator" in d["error"]["message"], d
    )
    s, d = req("DELETE", "/admin/users/1", admin)
    check("admin accounts can't be deleted (400)", s in (400, 404), d)

    print("  -- Website membership with a printed coupon --")
    fam3 = login(phone(), "CUSTOMER", "Web Family")["accessToken"]
    s, co = req("POST", "/me/membership/checkout", fam3, json={"planCode": "GOLD", "couponCode": cards_a[1]["code"]})
    check("checkout with the card's code: ₹1,769", s == 201 and co["order"]["amount"] == "1769.00", co)
    pid = co["order"]["paymentId"]
    s, link = req("POST", f"/payments/{pid}/checkout-link", fam3, json={"returnUrl": BASE + "/membership?done=1"})
    check("payment link that returns to the website", s == 200 and "/checkout?t=" in link.get("url", ""), link)
    token = link["url"].split("t=")[1].split("&")[0]
    s, d = req("POST", f"/payments/{pid}/checkout-complete", json={"token": token, "outcome": "paid"})
    s, me = req("GET", "/me", fam3)
    check(
        "paid on the website: Gold works for the same account in the app",
        d.get("status") == "PAID" and (me.get("membership") or {}).get("planCode") == "GOLD",
        me,
    )

    print("  -- App-store reviewer login --")
    review_phone = "6000000" + str(random.randint(100, 999))
    old = settings.REVIEW_LOGINS
    settings.REVIEW_LOGINS = f"{review_phone}:246810"
    try:
        with SessionLocal() as db:
            sent = otp.send_code(db, review_phone)
            check("reviewer number: no SMS and no test code shown", "dev_code" not in sent, sent)
            v = otp.verify_code(db, review_phone, "246810")
            check("reviewer logs in with the fixed code", v.get("is_new_user") is True, v)
            db.execute(delete(OtpCode).where(OtpCode.phone == review_phone))
            db.commit()
    finally:
        settings.REVIEW_LOGINS = old
    check("bad review entries are ignored", settings.model_copy(update={"REVIEW_LOGINS": "x,1:2,"}).review_logins == {})

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    marker = cleanup.start()
    try:
        sys.exit(main())
    except httpx.ConnectError:
        print("Could not reach the server. Is it running? (python run.py)")
        sys.exit(1)
    finally:
        cleanup.since(marker)
