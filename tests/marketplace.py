"""End-to-end checks for the app's money and matching flows (fake payment provider):
mediator sign-up and ID check, printed coupon batches, selling codes, customer membership with a
coupon, the mediator's bonus and payouts, matches, interests, contacts, shortlist, blocking.

Requires a running server:  python -m tests.marketplace
Removes everything it created at the end.
"""

import contextlib
import os
import random
import sys
from decimal import Decimal

import httpx
from dotenv import load_dotenv
from sqlalchemy import text

from tests import samples
from tests.cleanup import test_admin

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

load_dotenv()
BASE = os.getenv("SMOKE_BASE_URL", f"http://localhost:{os.getenv('PORT', '4001')}")
client = httpx.Client(base_url=BASE + "/api/v1", timeout=60)
passed = failed = 0
created_users: list[int] = []


def check(name: str, ok: bool, info=None) -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  pass  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {str(info)[:400] if info is not None else ''}")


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
    return random.choice("6789") + str(random.randint(100000000, 999999999))


def _add_bonus(mediator_id: int, amount: int) -> None:
    """Credits a redemption bonus directly: stands in for more families using the mediator's cards."""
    from app.database import engine

    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO partner_ledger (mediator_id, kind, amount, reference, title, detail, created_at)"
                " VALUES (:m, 'BONUS', :a, :r, 'Redemption bonus (test)', 'test', now())"
            ),
            {"m": mediator_id, "a": amount, "r": f"test-bonus:{mediator_id}:{random.randint(0, 10**9)}"},
        )


def sign_up(number: str, role: str, name: str, referral: str | None = None) -> tuple[str, int]:
    s, sent = req("POST", "/auth/otp/send", json={"phone": number})
    s, v = req("POST", "/auth/otp/verify", json={"phone": number, "code": sent["devCode"]})
    body = {"signupToken": v["signupToken"], "role": role, "name": name}
    if referral:
        body["referralCode"] = referral
    s, v = req("POST", "/auth/otp/complete-signup", json=body)
    created_users.append(v["user"]["id"])
    return v["accessToken"], v["user"]["id"]


def live_profile(token: str, admin: str, fields: dict) -> int:
    base = {
        "name": "Test",
        "heightCm": 165,
        "motherTongue": "Telugu",
        "maritalStatus": "NEVER_MARRIED",
        "religion": "HINDU",
        "caste": "Reddy",
        "city": "Hyderabad",
        "fatherOccupation": "Teacher",
        "motherOccupation": "Homemaker",
        "nativePlace": "Siddipet",
        "qualification": "B.Tech",
        "educationField": "ENGINEERING",
        "profession": "Software Engineer",
    }
    s, d = req("PATCH", "/me/profile", token, json={**base, **fields})
    assert s == 200, d
    req("POST", "/me/profile/photos", token, files={"file": ("a.jpg", samples.FACE, "image/jpeg")})
    req("POST", "/me/profile/accept-terms", token, json={"version": "2026-11"})
    s, d = req("POST", "/me/profile/submit", token)
    assert s == 200 and d["profile"]["status"] == "APPROVED", d  # live at once, no review
    return d["profile"]["id"]


def cleanup() -> None:
    from app.database import engine

    ids = list(created_users)
    if not ids:
        return
    with engine.begin() as c:
        profiles = tuple(
            r[0] for r in c.execute(text("SELECT id FROM customer_profiles WHERE user_id = ANY(:u)"), {"u": ids})
        )
        p = list(profiles) or [0]
        keys = [
            r[0] for r in c.execute(text("SELECT storage_key FROM profile_photos WHERE profile_id = ANY(:p)"), {"p": p})
        ]
        keys += [
            r[0]
            for r in c.execute(
                text(
                    "SELECT id_proof_key FROM partner_profiles WHERE user_id = ANY(:u) " "AND id_proof_key IS NOT NULL"
                ),
                {"u": ids},
            )
        ]
        for sql in (
            "DELETE FROM contact_views WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
            "DELETE FROM shortlists WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
            "DELETE FROM profile_blocks WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
            "DELETE FROM interests WHERE from_user_id = ANY(:u) OR to_profile_id = ANY(:p)",
            "DELETE FROM memberships WHERE user_id = ANY(:u)",
            "DELETE FROM partner_ledger WHERE mediator_id = ANY(:u)",
            "DELETE FROM payouts WHERE mediator_id = ANY(:u)",
            "DELETE FROM partner_coupons WHERE mediator_id = ANY(:u)",
            "DELETE FROM coupon_print_batches WHERE mediator_id = ANY(:u)",
            "DELETE FROM pack_orders WHERE mediator_id = ANY(:u)",
            "DELETE FROM partner_profiles WHERE user_id = ANY(:u)",
            "DELETE FROM payments WHERE mediator_id = ANY(:u)",
            "DELETE FROM profile_photos WHERE profile_id = ANY(:p)",
            "DELETE FROM customer_profiles WHERE id = ANY(:p)",
            "DELETE FROM notifications WHERE user_id = ANY(:u)",
            "DELETE FROM wallet_transactions WHERE wallet_id IN (SELECT id FROM wallets WHERE user_id = ANY(:u))",
            "DELETE FROM wallets WHERE user_id = ANY(:u)",
            "DELETE FROM refresh_tokens WHERE user_id = ANY(:u)",
            "UPDATE users SET referred_by_id = NULL WHERE referred_by_id = ANY(:u)",
            "DELETE FROM users WHERE id = ANY(:u)",
        ):
            c.execute(text(sql), {"u": ids, "p": p})
    from app.integrations import storage

    for key in keys:
        storage.delete(key)
    print(f"\n  cleaned up {len(ids)} test accounts and everything they made")


def main() -> int:
    print(f"Testing the marketplace against {BASE}\n")
    admin_phone, admin_password = test_admin()
    s, d = req("POST", "/auth/login", json={"phone": admin_phone, "password": admin_password})
    admin = d["accessToken"]
    created_users.append(d["user"]["id"])

    print("  -- Mediator sign-up and ID check --")
    med, med_id = sign_up(phone(), "MEDIATOR", "Ramakrishna Kandula")
    s, me = req("GET", "/partner/me", med)
    check("new mediator starts unverified", s == 200 and me["kycStatus"] == "NOT_SUBMITTED", me)
    check("partner code and referral link", me["partnerCode"] == f"MED-{med_id:04d}" and "/r/RK" in me["referralLink"])
    s, d = req("GET", "/partner/packs", med)
    check("mediators can't buy packs in the app any more", s == 404, d)
    details = {"name": "Ramakrishna Kandula", "businessName": "Sri Sai Bureau", "city": "Karimnagar"}

    def register(fields: dict, front: bytes | None = None, back: bytes | None = None):
        files = {}
        if front is not None:
            files["file"] = ("front.jpg", front, "image/jpeg")
        if back is not None:
            files["back"] = ("back.jpg", back, "image/jpeg")
        return req("POST", "/partner/registration", med, data={**details, **fields}, files=files or None)

    def field_error(d: dict, field: str) -> bool:
        return any(x.get("field") == field for x in d.get("error", {}).get("details", []))

    aadhaar = {"idProofType": "AADHAAR", "idProofNumber": samples.VALID_AADHAAR}
    s, d = register({"idProofType": "AADHAAR"}, samples.ID_FRONT, samples.ID_BACK)
    check("registration needs the ID number", s == 400 and field_error(d, "idProofNumber"), d)
    s, d = register({"idProofType": "AADHAAR", "idProofNumber": "1234 5678 9012"}, samples.ID_FRONT, samples.ID_BACK)
    check("a wrong Aadhaar number is refused (check digit)", s == 400 and field_error(d, "idProofNumber"), d)
    s, d = register({"idProofType": "PAN", "idProofNumber": "12345ABCDE"}, samples.ID_FRONT)
    check("a wrong PAN is refused", s == 400 and field_error(d, "idProofNumber"), d)
    s, d = register(aadhaar)
    check("registration needs the front of the card", s == 400 and field_error(d, "file"), d)
    s, d = register(aadhaar, samples.ID_FRONT)
    check("Aadhaar also needs the back of the card", s == 400 and field_error(d, "back"), d)
    if samples.CHECKS_ON:
        s, d = register(aadhaar, samples.NO_PERSON, samples.ID_BACK)
        check(
            "a front without the holder's photo: 'Upload the correct ID proof'",
            s == 400 and field_error(d, "file") and "Upload the correct ID proof" in str(d),
            d,
        )
        s, d = register({"idProofType": "AADHAAR"}, samples.NO_PERSON, samples.ID_BACK)
        check(
            "a wrong card and no number: the upload is reported first",
            s == 400 and field_error(d, "file") and "Upload" in d["error"]["details"][0]["message"],
            d,
        )
        s, d = register(aadhaar, samples.FACE_BLURRY, samples.ID_BACK)
        check("a blurry card is refused", s == 400 and "blurry" in str(d), d)
    s, d = register(aadhaar, samples.ID_FRONT, samples.ID_BACK)
    check(
        "registration sent: pending, only the last 4 Aadhaar digits kept",
        s == 200 and d["kycStatus"] == "PENDING" and d["idProofNumber"] == "XXXX XXXX 5246" and d["idProofHasBack"],
        d,
    )
    s, d = register({"idProofType": "PAN", "idProofNumber": "abcpk1234f"})
    check("switching to PAN needs a new photo", s == 400 and field_error(d, "file"), d)
    s, d = register({"idProofType": "PAN", "idProofNumber": "abcpk1234f"}, samples.ID_FRONT)
    check(
        "PAN: front only, number in capitals, old back removed",
        s == 200 and d["idProofNumber"] == "ABCPK1234F" and not d["idProofHasBack"],
        d,
    )
    s, d = register({"idProofType": "VOTER_ID", "idProofNumber": "abc1234567"}, samples.ID_FRONT, samples.ID_BACK)
    check("Voter ID with both sides", s == 200 and d["idProofNumber"] == "ABC1234567" and d["idProofHasBack"], d)
    s, d = register({"idProofType": "VOTER_ID", "idProofNumber": "ABC1234567", "city": "Warangal"})
    check("details can change without uploading the card again", s == 200 and d["city"] == "Warangal", d)
    s, d = req("GET", "/admin/partners?status=PENDING", admin)
    check("Admin sees the mediator waiting", any(p["userId"] == med_id for p in d["data"]), d)
    s, d = req("GET", f"/admin/partners/{med_id}/id-proof", admin)
    check("Admin can open the front", s == 200 and d.content == samples.ID_FRONT)
    s, d = req("GET", f"/admin/partners/{med_id}/id-proof?side=back", admin)
    check("Admin can open the back", s == 200 and d.content == samples.ID_BACK)
    s, d = req("POST", f"/admin/partners/{med_id}/kyc", admin, json={"decision": "VERIFIED"})
    check("Admin verifies", s == 200 and d["kycStatus"] == "VERIFIED", d)

    print("  -- Printed coupons from Admin --")
    s, d = req("POST", "/admin/coupon-batches", admin, json={"mediatorId": med_id, "planCode": "GOLD", "count": 0})
    check("a batch of 0 is refused", s == 400, d)
    s, d = req("POST", "/admin/coupon-batches", admin, json={"mediatorId": 0, "planCode": "GOLD", "count": 5})
    check("an unknown mediator is refused (404)", s == 404, d)
    s, d = req("POST", "/admin/coupon-batches", med, json={"mediatorId": med_id, "planCode": "GOLD", "count": 5})
    check("a mediator can't make coupons (403)", s == 403, d)
    s, batch = req(
        "POST",
        "/admin/coupon-batches",
        admin,
        json={"mediatorId": med_id, "planCode": "GOLD", "count": 25, "note": "Karimnagar visit"},
    )
    bid = batch.get("id")
    check(
        "Admin makes 25 Gold coupons for the mediator, cards C<batch>-001 to -025",
        s == 201
        and batch["count"] == 25
        and batch["inStock"] == 25
        and batch["firstCard"] == f"C{bid}-001"
        and batch["lastCard"] == f"C{bid}-025"
        and batch["printedAt"] is None,
        batch,
    )
    s, sheet = req("GET", f"/admin/coupon-batches/{bid}", admin)
    cards = sheet.get("coupons", [])
    check(
        "the print sheet lists 25 cards with codes like HALDI-RK-XXXX",
        len(cards) == 25
        and len({x["code"] for x in cards}) == 25
        and all(x["code"].startswith("HALDI-RK-") and x["status"] == "AVAILABLE" for x in cards)
        and cards[2]["cardNo"] == f"C{bid}-003",
        cards[:3],
    )
    s, d = req("POST", f"/admin/coupon-batches/{bid}/printed", admin)
    check("printing is recorded", s == 200 and d["printCount"] == 1 and d["printedAt"], d)
    s, d = req("POST", f"/admin/coupon-batches/{bid}/handed-over", admin)
    check("handing over is recorded", s == 200 and d["handedOverAt"], d)
    s, d = req("POST", f"/admin/coupon-batches/{bid}/handed-over", admin)
    check("handing over twice is refused (409)", s == 409, d)
    s, d = req("GET", "/me/notifications?page=1&limit=10", med)
    kinds = {n["kind"] for n in d.get("data", [])}
    check("the mediator was told both times", {"COUPONS_ISSUED", "COUPONS_HANDED_OVER"} <= kinds, kinds)
    s, lst = req("GET", "/partner/coupons?limit=100", med)
    check(
        "the mediator sees 25 coupons with card numbers, nothing paid",
        lst["counts"]["available"] == 25 and lst["data"][0]["cardNo"] and lst["data"][0]["unitCost"] == "0.00",
        lst["counts"],
    )
    s, d = req("GET", f"/partner/coupons?q=C{bid}-003", med)
    check("the mediator can find a card by its number", d["total"] == 1 and d["data"][0]["code"] == cards[2]["code"], d)
    s, extra = req(
        "POST", "/admin/coupon-batches", admin, json={"mediatorId": med_id, "planCode": "SILVER", "count": 2}
    )
    s, d = req("DELETE", f"/admin/coupon-batches/{extra['id']}", admin)
    s, d = req("GET", f"/admin/coupon-batches?mediatorId={med_id}", admin)
    check("a batch made by mistake can be deleted", d["total"] == 1 and d["data"][0]["id"] == bid, d)

    print("  -- Selling --")
    s, nxt = req("GET", "/partner/coupons/next?tier=GOLD", med)
    code = nxt["coupon"]
    sale = {"name": "Padma Velpula", "phone": "9948255310", "price": 300, "via": "WHATSAPP"}
    s, d = req("POST", f"/partner/coupons/{code['id']}/sell", med, json=sale)
    check("can't charge more than the coupon value", s == 400 and d["error"]["details"][0]["field"] == "price", d)
    s, d = req("POST", f"/partner/coupons/{code['id']}/sell", med, json={**sale, "price": 150})
    check(
        "sold for ₹150 (all of it is the mediator's)",
        s == 200 and d["status"] == "SOLD" and d["profit"] == "150.00",
        d,
    )
    s, other = req("GET", "/partner/coupons/next?tier=GOLD", med)
    oid = other["coupon"]["id"]
    req("POST", f"/partner/coupons/{oid}/sell", med, json={**sale, "name": "Anusha P", "price": 180})
    s, d = req("POST", f"/partner/coupons/{oid}/cancel-sale", med)
    check("cancel a sale: back to available", s == 200 and d["status"] == "AVAILABLE", d)
    s, d = req("GET", "/partner/families", med)
    check("families list shows the sold code as pending", d["counts"]["pending"] == 1, d["counts"])

    print("  -- Customer membership with the coupon --")
    pp = req("GET", "/partner/me", med)[1]
    groom, groom_id = sign_up(phone(), "CUSTOMER", "Karthik Velpula", referral=pp["referralCode"])
    bride, bride_id = sign_up(phone(), "CUSTOMER", "Sravya Reddy")
    s, d = req("GET", "/membership/plans", groom)
    check(
        "three plans: Gold 3 months ₹999, Silver 6 months ₹2,999, Platinum 1 year ₹3,999",
        [(p["code"], p["months"], p["price"]) for p in d["data"]]
        == [("GOLD", 3, "999.00"), ("SILVER", 6, "2999.00"), ("PLATINUM", 12, "3999.00")],
        d,
    )
    s, d = req("POST", "/me/membership/quote", groom, json={"planCode": "GOLD", "couponCode": "HALDI-XX-0000"})
    check("a wrong code is explained", s == 400 and "isn't valid" in d["error"]["message"], d)
    s, d = req("POST", "/me/membership/quote", groom, json={"planCode": "SILVER", "couponCode": code["code"]})
    check("a Gold coupon also works on the bigger Silver plan", s == 200 and d["discount"] == "200.00", d)
    s, q = req("POST", "/me/membership/quote", groom, json={"planCode": "GOLD", "couponCode": code["code"].lower()})
    check(
        "Gold with coupon: 999 − 200 + 144 GST = 943",
        s == 200
        and q["total"] == "943.00"
        and q["gst"] == "144.00"
        and q["coupon"]["mediatorName"] == "Ramakrishna Kandula",
        q,
    )
    s, co = req(
        "POST", "/me/membership/checkout", groom, json={"planCode": "GOLD", "couponCode": code["code"], "method": "UPI"}
    )
    check("checkout creates the order", s == 201 and co["order"]["amount"] == "943.00", co)
    s, d = req("POST", f"/payments/{co['order']['paymentId']}/fake-pay", groom)
    s, o = req("GET", f"/me/membership/orders/{co['membershipId']}", groom)
    check("paid: membership active with a transaction id", o["status"] == "ACTIVE" and o["transactionId"], o)
    s, mine = req("GET", "/me/membership", groom)
    check(
        "my membership: Gold, coupon listed",
        mine["active"]["plan"]["code"] == "GOLD"
        and mine["coupons"][0]["code"] == code["code"]
        and mine["coupons"][0]["saved"] == "200.00",
        mine,
    )
    s, me = req("GET", "/me", groom)
    check("/me shows the Gold badge", me["membership"]["planCode"] == "GOLD", me)
    s, d = req("POST", "/me/membership/quote", bride, json={"planCode": "GOLD", "couponCode": code["code"]})
    check("a used coupon can't be used again", s == 400 and "already been used" in d["error"]["message"], d)

    print("  -- Mediator bonus, earnings, payouts --")
    s, dash = req("GET", "/partner/dashboard", med)
    check(
        "dashboard: ₹150 sale + ₹100 bonus this month, ₹100 withdrawable",
        dash["earnedThisMonth"] == "250.00" and dash["withdrawable"] == "100.00" and dash["redeemed"] == 1,
        dash,
    )
    check("recent activity starts with the bonus", dash["recent"][0]["kind"] == "BONUS", dash["recent"][:1])
    s, e = req("GET", "/partner/earnings", med)
    check("earnings by month", e["total"] == "250.00" and e["months"][-1]["amount"] == "250.00", e)
    s, d = req("POST", "/partner/payouts", med)
    check("payout needs a bank account", s == 400 and "bank" in d["error"]["message"], d)
    s, d = req(
        "PUT",
        "/partner/bank",
        med,
        json={"holder": "Ramakrishna K", "bankName": "SBI", "ifsc": "sbin0004821", "accountNumber": "30214567821"},
    )
    check("bank saved and masked", s == 200 and d["bank"]["label"] == "SBI ••••7821", d)
    s, d = req("POST", "/partner/payouts", med)
    check("₹100 is below the ₹500 minimum payout", s == 400 and "500" in d["error"]["message"], d)
    _add_bonus(med_id, 400)  # as if four more families had used Gold cards
    s, po = req("POST", "/partner/payouts", med)
    check("payout of ₹500 requested", s == 201 and po["amount"] == "500.00" and po["status"] == "REQUESTED", po)
    s, d = req("POST", "/partner/payouts", med)
    check("nothing left to withdraw", s == 400, d)
    s, d = req("POST", f"/admin/payouts/{po['id']}", admin, json={"status": "FAILED", "reason": "Account closed"})
    s, e = req("GET", "/partner/earnings", med)
    check("failed payout returns the money", e["withdrawable"] == "500.00" and e["lastPayout"]["status"] == "FAILED", e)
    s, po2 = req("POST", "/partner/payouts", med)
    s, d = req("POST", f"/admin/payouts/{po2['id']}", admin, json={"status": "PAID", "utr": "UTR123"})
    check("Admin marks it paid", s == 200 and d["status"] == "PAID", d)

    print("  -- Matches, contacts, interests --")
    s, d = req("GET", "/matches", groom)
    check("matches need a profile with gender", s == 409 and d["error"]["code"] == "PROFILE_INCOMPLETE", d)
    gp = live_profile(
        groom,
        admin,
        {
            "name": "Karthik",
            "surname": "Velpula",
            "gender": "MALE",
            "dateOfBirth": "1997-08-14",
            "prefAgeMin": 24,
            "prefAgeMax": 30,
            "prefCommunities": "Reddy, Velama",
            "prefLocations": "Hyderabad",
            "nakshatram": "Rohini",
            "rasi": "Vrishabha",
        },
    )
    bp = live_profile(
        bride,
        admin,
        {
            "name": "Sravya",
            "surname": "Reddy",
            "gender": "FEMALE",
            "dateOfBirth": "2000-03-02",
            "contactPerson": "Mother · Lakshmi",
            "hideIncome": True,
            "annualIncome": "12-18 LPA",
            "horoscopePrivate": True,
            "rasi": "Kanya",
            "nakshatram": "Hastham",
        },
    )
    s, d = req("GET", "/matches?limit=100", groom)
    card = next((c for c in d["data"] if c["id"] == bp), None)
    check("the bride is in the groom's matches", s == 200 and card is not None, d)
    check("match percent from preferences", card and card["matchPercent"] >= 80 and card["name"] == "Sravya R.", card)
    s, d = req("GET", "/search?communities=Reddy&ageMin=24&ageMax=30&locations=Hyderabad&limit=100", groom)
    check("search with filters finds her", any(c["id"] == bp for c in d["data"]), d)
    s, d = req("GET", "/search?communities=Kamma&limit=100", groom)
    check("a filter that doesn't fit leaves her out", all(c["id"] != bp for c in d["data"]))
    s, v = req("GET", f"/matches/{bp}", groom)
    check(
        "profile view: contact can be unlocked (no limit)",
        v["contact"]["state"] == "CAN_UNLOCK" and v["contact"]["limit"] is None and v["contact"]["phone"] is None,
        v.get("contact"),
    )
    check(
        "members see hidden income; private horoscope stays hidden",
        v["annualIncome"] == "12-18 LPA" and v["horoscopeHidden"] and v["rasi"] is None,
        v,
    )
    s, c = req("POST", f"/matches/{bp}/contact", groom)
    check("unlocked: number and who answers", c["state"] == "UNLOCKED" and c["person"] == "Mother · Lakshmi", c)
    s, d = req("GET", f"/matches/{gp}", bride)
    check("members only: no plan, no profiles (403)", s == 403 and d["error"]["code"] == "MEMBERSHIP_REQUIRED", d)
    s, d = req("GET", "/search", bride)
    check("...no search either", s == 403 and d["error"]["code"] == "MEMBERSHIP_REQUIRED", d)
    s, d = req("POST", f"/matches/{gp}/interest", bride)
    check("non-member can't send interests", s == 403 and d["error"]["code"] == "MEMBERSHIP_REQUIRED", d)
    # A Gold checkout left open in another tab, then Platinum bought first.
    s, gold_open = req("POST", "/me/membership/checkout", bride, json={"planCode": "GOLD", "method": "UPI"})
    s, co = req("POST", "/me/membership/checkout", bride, json={"planCode": "PLATINUM", "method": "UPI"})
    req("POST", f"/payments/{co['order']['paymentId']}/fake-pay", bride)
    s, mine = req("GET", "/me/membership", bride)
    check(
        "Platinum lasts 1 year",
        mine["active"]["plan"]["months"] == 12 and 364 <= mine["active"]["daysLeft"] <= 366,
        mine.get("active"),
    )
    s, d = req("POST", "/me/membership/quote", bride, json={"planCode": "GOLD"})
    check("with Platinum active, Gold can't be bought", s == 400 and "renew Platinum" in d["error"]["message"], d)
    s, d = req("POST", "/me/membership/checkout", bride, json={"planCode": "SILVER", "method": "UPI"})
    check("...nor Silver", s == 400, d)
    s, d = req("POST", f"/me/membership/orders/{gold_open['membershipId']}/retry", bride, json={"method": "UPI"})
    check("...nor by retrying an old Gold order", s == 400, d)
    s, d = req("POST", "/me/membership/quote", bride, json={"planCode": "PLATINUM"})
    check("renewing Platinum is allowed", s == 200 and d["total"] == "4719.00", d)
    s, d = req("POST", "/me/membership/quote", groom, json={"planCode": "SILVER"})
    check("Gold member can move up to Silver", s == 200, d)
    req("POST", f"/payments/{gold_open['order']['paymentId']}/fake-pay", bride)
    s, mine = req("GET", "/me/membership", bride)
    check(
        "a Gold payment finishing late adds 3 months to Platinum, no downgrade",
        mine["active"]["plan"]["code"] == "PLATINUM" and 453 <= mine["active"]["daysLeft"] <= 457,
        mine.get("active"),
    )
    s, d = req("POST", f"/matches/{bp}/interest", groom)
    check("groom sends an interest", s == 200 and d["status"] == "PENDING", d)
    s, d = req("GET", "/interests?box=received", bride)
    item = d["data"][0] if d.get("data") else {}
    check("bride received it", d["counts"]["received"] == 1 and item.get("profile", {}).get("id") == gp, d)
    s, d = req("POST", f"/interests/{item['id']}/respond", bride, json={"decision": "ACCEPTED"})
    check("bride accepts", d["status"] == "ACCEPTED", d)
    s, v = req("GET", f"/matches/{gp}", bride)
    check(
        "accepted interest unlocks contacts for both",
        v["contact"]["state"] == "UNLOCKED" and v["contact"]["unlockedBy"] == "INTEREST",
        v.get("contact"),
    )
    s, v = req("GET", f"/matches/{bp}", groom)
    check("...and shows her horoscope now", v["rasi"] == "Kanya", v.get("rasi"))
    s, d = req("GET", "/me/notifications?page=1&limit=10", groom)
    check("groom was told", any(n["kind"] == "INTEREST_ACCEPTED" for n in d["data"]), d)
    s, d = req("GET", "/interests?box=accepted", groom)
    check("accepted tab with the number", d["counts"]["accepted"] == 1 and d["data"][0]["contact"]["phone"], d)
    s, d = req("GET", "/me/membership", groom)
    check(
        "usage counted: 1 interest, 1 contact", d["active"]["interestsUsed"] == 1 and d["active"]["contactsUsed"] == 1
    )

    print("  -- Shortlist and blocking --")
    req("PUT", f"/matches/{bp}/shortlist", groom)
    s, d = req("GET", "/matches?tab=shortlisted", groom)
    check("shortlisted tab", [c["id"] for c in d["data"]] == [bp] and d["data"][0]["shortlisted"], d)
    req("DELETE", f"/matches/{bp}/shortlist", groom)
    s, d = req("GET", "/matches?tab=shortlisted", groom)
    check("removed from shortlist", d["data"] == [], d)
    s, d = req("POST", f"/matches/{bp}/block", groom, json={"reason": "Test", "report": True})
    s, d = req("GET", f"/matches/{bp}", groom)
    check("a blocked profile is gone for me", s == 404 and d["error"]["code"] == "PROFILE_REMOVED", d)

    s, d = req("GET", "/partner/me", med)
    check("mediator stats: 1 sold, 1 family joined", d["couponsSold"] == 1 and d["familiesJoined"] == 1, d)

    print("  -- Horoscope, browser checkout, admin --")
    s, d = req("GET", "/search?limit=100&communities=Reddy", bride)
    gp_card = next((c for c in d.get("data", []) if c["id"] == gp), None)
    check(
        "gunas out of 36 on the card",
        gp_card is not None and gp_card["gunas"] is not None and 0 <= gp_card["gunas"] <= 36,
        gp_card,
    )
    g = gp_card["gunas"] if gp_card else 0
    s, d = req("GET", f"/search?limit=100&minGunas={int(g) + 1}", bride)
    check("min-gunas filter leaves out a weaker match", all(c["id"] != gp for c in d["data"]), d)
    s, d = req("GET", f"/search?limit=100&minGunas={max(1, int(g))}", bride)
    check("...and keeps a strong enough one", any(c["id"] == gp for c in d["data"]), d)

    s, co = req("POST", "/me/membership/checkout", groom, json={"planCode": "SILVER", "method": "UPI"})
    pid = co["order"]["paymentId"]
    s, link = req("POST", f"/payments/{pid}/checkout-link", groom, json={"returnUrl": "haldi://payment"})
    check("checkout link issued", s == 200 and "/checkout?t=" in link["url"], link)
    page_res = httpx.get(link["url"], timeout=30)
    check(
        "payment page opens without a login",
        page_res.status_code == 200 and "Haldi membership" in page_res.text,
        page_res.status_code,
    )
    token = link["url"].split("t=")[1].split("&")[0]
    s, d = req("POST", f"/payments/{pid}/checkout-complete", json={"token": token + "x", "outcome": "paid"})
    check("a tampered link is refused", s == 401, d)
    s, d = req("POST", f"/payments/{pid}/checkout-complete", json={"token": token, "outcome": "paid"})
    check("paying on the page activates the membership", d.get("status") == "PAID", d)
    s, me = req("GET", "/me", groom)
    check("groom moved up to Silver", (me.get("membership") or {}).get("planCode") == "SILVER", me)
    s, d = req("POST", f"/payments/{pid}/checkout-link", groom, json={"returnUrl": "haldi://payment"})
    check("no new link for a finished payment", s == 400, d)

    s, d = req("GET", "/admin/business/overview", admin)
    check(
        "admin overview counts memberships and coupons",
        s == 200 and d["memberships"]["sold"] >= 2 and d["coupons"]["redeemed"] >= 1,
        d,
    )
    s, d = req("GET", "/admin/business/monthly?months=3", admin)
    check("monthly figures", s == 200 and len(d["data"]) == 3 and d["data"][-1]["membershipsSold"] >= 2, d)
    s, d = req("GET", "/admin/business/mediators?q=Ramakrishna", admin)
    row = next((r for r in d["data"] if r["id"] == med_id), {})
    check(
        "mediator figures",
        row.get("codesIssued") == 25 and row.get("redeemed") == 1 and row.get("paidOut") == "500.00",
        row,
    )
    s, d = req("GET", f"/admin/partner-coupons?mediatorId={med_id}&status=REDEEMED", admin)
    check(
        "admin sees the redeemed code and its card",
        d["total"] == 1 and d["data"][0]["code"] == code["code"] and d["data"][0]["cardNo"].startswith(f"C{bid}-"),
        d,
    )
    s, d = req("DELETE", f"/admin/coupon-batches/{bid}", admin)
    check("a batch with a used card can't be deleted (409)", s == 409, d)
    s, d = req("GET", "/admin/memberships?q=Karthik", admin)
    check("admin sees the groom's membership", any(m["customerId"] == groom_id for m in d["data"]), d)
    s, plans = req("GET", "/admin/plans", admin)
    silver = next(p for p in plans["data"] if p["code"] == "SILVER")
    s, d = req("PATCH", "/admin/plans/SILVER", admin, json={"price": float(silver["price"]) + 1})
    new_silver = next(p for p in d["data"] if p["code"] == "SILVER")
    check("admin changes a plan price", Decimal(new_silver["price"]) == Decimal(silver["price"]) + 1, new_silver)
    req("PATCH", "/admin/plans/SILVER", admin, json={"price": float(silver["price"])})
    res = client.get("/admin/business/export/coupons.csv", headers={"Authorization": f"Bearer {admin}"})
    check("coupons CSV", res.status_code == 200 and code["code"] in res.text)
    return 0


if __name__ == "__main__":
    try:
        main()
    finally:
        cleanup()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
