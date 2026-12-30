"""End-to-end profile checks: drafting, validation, photos, terms, going live, hiding, direct upload, linking.

Requires a running server:  python -m tests.profiles
"""

import contextlib
import os
import random
import sys

import httpx
from dotenv import load_dotenv

from tests import cleanup, samples

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

load_dotenv()
BASE = os.getenv("SMOKE_BASE_URL", f"http://localhost:{os.getenv('PORT', '4001')}")
client = httpx.Client(base_url=BASE + "/api/v1", timeout=60)
passed = failed = 0

PNG = b"\x89PNG\r\n\x1a\n"  # PNG signature
FULL = {
    "surname": "Ginna",
    "name": "Bindhu Madhavi",
    "motherTongue": "Telugu",
    "city": "Hyderabad",
    "gender": "FEMALE",
    "dateOfBirth": "1998-03-14",
    "timeOfBirth": "06:45",
    "birthplace": "Vijayawada",
    "heightCm": 160,
    "nakshatram": "Rohini",
    "rasi": "Vrishabha",
    "sign": "Taurus",
    "complexion": "Wheatish",
    "fairness": "Fair",
    "maritalStatus": "NEVER_MARRIED",
    "religion": "HINDU",
    "caste": "Kamma",
    "employedAt": "Infosys",
    "qualification": "B.Tech",
    "annualIncome": "6-8 LPA",
    "profession": "Software Engineer",
    "currentAddress": "Madhapur, Hyderabad",
    "fatherName": "Ramesh Ginna",
    "fatherOccupation": "Business",
    "motherName": "Lakshmi Ginna",
    "motherOccupation": "Homemaker",
    "siblingsCount": 1,
    "siblingsDetails": "Brother Sai, married",
    "nativePlace": "Guntur",
    "familyAddress": "Brodipet, Guntur",
    "preference1": "Educated, settled in Hyderabad",
    "preference2": "Same community preferred",
}


def check(name: str, ok: bool, info=None) -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  pass  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {info if info is not None else ''}")


def req(method: str, path: str, token: str | None = None, **kw):
    r = client.request(method, path, headers={"Authorization": f"Bearer {token}"} if token else {}, **kw)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r


def phone() -> str:
    return "9" + str(random.randint(100000000, 999999999))


def signup(role: str, name: str, number: str | None = None) -> tuple[str, str]:
    number = number or phone()
    s, sent = req("POST", "/auth/otp/send", json={"phone": number})
    s, v = req("POST", "/auth/otp/verify", json={"phone": number, "code": sent["devCode"]})
    s, d = req("POST", "/auth/otp/complete-signup", json={"signupToken": v["signupToken"], "role": role, "name": name})
    return d["accessToken"], number


def upload(path: str, token: str, data: bytes, name: str = "photo.png", kind: str = "image/png"):
    return req("POST", path, token, files={"file": (name, data, kind)})


def main() -> int:
    print(f"Testing profiles against {BASE}\n")
    admin_phone, admin_password = cleanup.test_admin()
    s, d = req("POST", "/auth/login", json={"phone": admin_phone, "password": admin_password})
    admin = d["accessToken"]
    cust, cust_phone = signup("CUSTOMER", "Bindhu")

    # A new customer's profile
    s, d = req("GET", "/me/profile", cust)
    p = d.get("profile", {})
    check(
        "a new customer has a DRAFT profile with a code, nothing filled, a list of what's missing",
        s == 200
        and p["status"] == "DRAFT"
        and p["profileCode"].startswith("HP")
        and p["name"] == "Bindhu"
        and not p["isComplete"]
        and {"gender", "dateOfBirth", "photos", "termsAccepted"} <= set(p["missingFields"]),
        d,
    )
    s, d = req("GET", "/me", cust)
    check("GET /me shows the short profile summary", s == 200 and d["profile"]["status"] == "DRAFT", d)

    # Field rules
    s, d = req("PATCH", "/me/profile", cust, json={"dateOfBirth": "2015-01-01"})
    check("under 18 is refused (400)", s == 400 and "18" in str(d), d)
    s, d = req("PATCH", "/me/profile", cust, json={"heightCm": 300, "religion": "XYZ"})
    check(
        "height 300 cm and an unknown religion are refused, both listed (400)",
        s == 400 and len(d["error"]["details"]) == 2,
        d,
    )
    s, d = req("PATCH", "/me/profile", cust, json={"name": "   "})
    check("a blank name is refused (400)", s == 400, d)

    s, d = req("PATCH", "/me/profile", cust, json={"surname": "  Ginna  "})
    check("part of the form can be saved (spaces trimmed)", s == 200 and d["profile"]["surname"] == "Ginna", d)

    s, d = req("POST", "/me/profile/submit", cust)
    check(
        "submitting a half-filled profile is refused and lists what's missing (400)",
        s == 400 and len(d["error"]["details"]) > 10 and d["error"]["details"][0]["message"] == "Required",
        d,
    )

    s, d = req("PATCH", "/me/profile", cust, json={**FULL, "contactPhone": cust_phone})
    p = d["profile"]
    check(
        "the whole form saves; only photos and Terms are still missing",
        s == 200 and sorted(p["missingFields"]) == ["photos", "termsAccepted"] and p["timeOfBirth"] == "06:45:00",
        p,
    )

    # Photos
    s, d = upload("/me/profile/photos", cust, b"this is not a photo", "notes.txt", "text/plain")
    check("a file that isn't a photo is refused (400)", s == 400 and "JPEG, PNG or WEBP" in str(d), d)
    s, d = upload("/me/profile/photos", cust, PNG + b"x" * (5 * 1024 * 1024))
    check("a photo bigger than 5 MB is refused (400)", s == 400 and "5 MB" in str(d), d)
    if samples.CHECKS_ON:
        s, d = upload("/me/profile/photos", cust, samples.FACE_BLURRY, "b.jpg", "image/jpeg")
        check("a blurry photo is refused (400)", s == 400 and "blurry" in str(d), d)
        s, d = upload("/me/profile/photos", cust, samples.NO_PERSON, "n.jpg", "image/jpeg")
        check("a photo without a person is refused (400)", s == 400 and "couldn't find a face" in str(d), d)
    photo_bytes = samples.face(2000)
    s, d = upload("/me/profile/photos", cust, photo_bytes, "photo.jpg", "image/jpeg")
    photo = d["profile"]["photos"][0] if s == 201 else {}
    check(
        "a real photo is added as photo 1",
        s == 201 and photo.get("position") == 1 and photo.get("contentType") == "image/jpeg",
        d,
    )

    s, r = req("GET", photo["url"].replace("/api/v1", ""), cust)
    check("the owner can see their photo (the exact bytes come back)", s == 200 and r.content == photo_bytes, s)
    other, _ = signup("CUSTOMER", "Someone Else")
    s, _ = req("GET", photo["url"].replace("/api/v1", ""), other)
    check("another customer can't see it (403)", s == 403, s)
    s, r = req("GET", photo["url"].replace("/api/v1", ""), admin)
    check("Admin can see it", s == 200, s)

    # Terms + submit
    s, d = req("POST", "/me/profile/accept-terms", cust, json={"version": "2026-11"})
    check("Terms accepted: now the profile is complete", s == 200 and d["profile"]["isComplete"], d)
    s, d = req("POST", "/me/profile/submit", cust)
    check(
        "submitted: live at once, no Admin review",
        s == 200 and d["profile"]["status"] == "APPROVED" and d["profile"]["approvedAt"],
        d,
    )
    s, d = req("POST", "/me/profile/submit", cust)
    check("pressing submit twice is safe", s == 200 and d["profile"]["status"] == "APPROVED", d)
    pid = d["profile"]["id"]

    # Admin can still take a profile down
    s, d = req("GET", "/admin/profiles", admin, params={"status": "APPROVED", "q": d["profile"]["profileCode"]})
    check(
        "Admin finds it among live profiles by its code",
        s == 200 and d["total"] == 1 and d["data"][0]["photoCount"] == 1,
        d,
    )
    s, d = req("GET", "/admin/profiles", admin, params={"status": "SUBMITTED"})
    check("there is no 'waiting for review' list any more (400)", s == 400, s)
    s, d = req("POST", f"/admin/profiles/{pid}/status", admin, json={"status": "REJECTED"})
    check("asking for changes without a reason is refused (400)", s == 400, d)
    s, d = req(
        "POST",
        f"/admin/profiles/{pid}/status",
        admin,
        json={"status": "REJECTED", "note": "Please add a clear face photo"},
    )
    check("Admin asks for changes with a reason", s == 200 and d["profile"]["status"] == "REJECTED", d)
    s, d = req("GET", "/me/profile", cust)
    check(
        "the customer sees REJECTED and why",
        d["profile"]["status"] == "REJECTED" and d["profile"]["statusNote"] == "Please add a clear face photo",
        d,
    )
    s, d = req("POST", "/me/profile/submit", cust)
    check(
        "after fixing it, submitting puts it live again",
        s == 200 and d["profile"]["status"] == "APPROVED" and d["profile"]["statusNote"] is None,
        d,
    )
    s, d = req("PATCH", "/me/profile", cust, json={"professsion": "ignored"} | {"profession": "Senior Engineer"})
    check("editing a live profile keeps it live", s == 200 and d["profile"]["status"] == "APPROVED", d)
    s, d = req("POST", f"/admin/profiles/{pid}/status", admin, json={"status": "HIDDEN", "note": "Fake details"})
    check("Admin hides it", s == 200 and d["profile"]["status"] == "HIDDEN", d)
    s, d = req("POST", "/me/profile/submit", cust)
    check("a hidden profile can't put itself back (409)", s == 409, d)
    s, d = req("POST", f"/admin/profiles/{pid}/status", admin, json={"status": "APPROVED"})
    check("Admin restores it", s == 200 and d["profile"]["status"] == "APPROVED", d)

    # At most 6 photos
    for _ in range(5):
        s, d = upload("/me/profile/photos", cust, samples.face(500), "p.jpg", "image/jpeg")
    check("photos 2 to 6 are added", s == 201 and len(d["profile"]["photos"]) == 6, d)
    s, d = upload("/me/profile/photos", cust, samples.face(500), "p.jpg", "image/jpeg")
    check("a 7th photo is refused (409)", s == 409, d)
    s, d = req("DELETE", f"/me/profile/photos/{photo['id']}", cust)
    check(
        "deleting photo 1: the others move up to positions 1-5",
        s == 200 and [ph["position"] for ph in d["profile"]["photos"]] == [1, 2, 3, 4, 5],
        d,
    )

    # Direct Upload + linking
    s, d = req("POST", "/admin/profiles", admin, json={"name": "Only A Name"})
    check(
        "Direct Upload with empty required fields is refused, listing them (400)",
        s == 400 and len(d["error"]["details"]) >= 12,
        d,
    )
    future_phone = phone()
    s, d = req("POST", "/admin/profiles", admin, json={**FULL, "name": "Kavya", "contactPhone": future_phone})
    ap = d.get("profile", {})
    check(
        "Admin creates a complete profile: APPROVED at once, no login yet",
        s == 201 and ap["status"] == "APPROVED" and ap["source"] == "ADMIN" and ap["userId"] is None,
        d,
    )
    s, d = upload(f"/admin/profiles/{ap['id']}/photos", admin, samples.face(800), "p.jpg", "image/jpeg")
    check("Admin adds a photo to it", s == 201 and len(d["profile"]["photos"]) == 1, d)

    kavya, _ = signup("CUSTOMER", "Kavya R", future_phone)
    s, d = req("GET", "/me/profile", kavya)
    check(
        "when Kavya signs up with that phone, the Admin-made profile becomes hers (same code, approved)",
        s == 200 and d["profile"]["profileCode"] == ap["profileCode"] and d["profile"]["status"] == "APPROVED",
        d,
    )

    s, d = req("POST", "/admin/profiles", admin, json={**FULL, "contactPhone": future_phone})
    check("Direct Upload for someone who already has an account + profile is refused (409)", s == 409, d)

    # Who may do what
    med, _ = signup("MEDIATOR", "Test Mediator")
    s, _ = req("GET", "/me/profile", med)
    check("a mediator has no matrimony profile screen (403)", s == 403, s)
    s, _ = req("GET", "/admin/profiles", cust)
    check("a customer can't search all profiles (403)", s == 403, s)
    s, _ = req("GET", "/me/profile")
    check("no login, no profile (401)", s == 401, s)

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    marker = cleanup.start()
    try:
        sys.exit(main())
    except httpx.ConnectError:
        print("Could not reach the server. Is it running? (python local.py)")
        sys.exit(1)
    finally:
        cleanup.since(marker)
