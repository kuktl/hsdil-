"""End-to-end checks for the members-only home: plans and the renew screen, categories with
counts, NRI and job-sector listings, the Brides/Grooms switch, "who viewed my profile",
the horoscope file, blocked profiles, and the delete reason.

Requires a running server:  python -m tests.browse
"""

import contextlib
import os
import random
import sys

import httpx
from dotenv import load_dotenv
from sqlalchemy import text

from app.database import engine
from tests import cleanup, samples

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

load_dotenv()
BASE = os.getenv("SMOKE_BASE_URL", f"http://localhost:{os.getenv('PORT', '4001')}")
client = httpx.Client(base_url=BASE + "/api/v1", timeout=60)
PDF = b"%PDF-1.4\n% horoscope\n"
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


def sign_up(name: str) -> str:
    number = phone()
    s, sent = req("POST", "/auth/otp/send", json={"phone": number})
    s, v = req("POST", "/auth/otp/verify", json={"phone": number, "code": sent["devCode"]})
    s, v = req(
        "POST", "/auth/otp/complete-signup", json={"signupToken": v["signupToken"], "role": "CUSTOMER", "name": name}
    )
    return v["accessToken"]


def live_profile(token: str, admin: str, fields: dict) -> int:
    base = {
        "name": "Test",
        "heightCm": 165,
        "dateOfBirth": "1998-05-10",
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
        "contactPhone": "9848012345",
    }
    s, d = req("PATCH", "/me/profile", token, json={**base, **fields})
    assert s == 200, d
    req("POST", "/me/profile/photos", token, files={"file": ("a.jpg", samples.FACE, "image/jpeg")})
    req("POST", "/me/profile/accept-terms", token, json={"version": "2026-11"})
    s, d = req("POST", "/me/profile/submit", token)
    assert s == 200, d
    assert d["profile"]["status"] == "APPROVED", d  # live at once, no review
    pid = d["profile"]["id"]
    return pid


def pay(token: str, plan: str) -> None:
    s, co = req("POST", "/me/membership/checkout", token, json={"planCode": plan, "method": "UPI"})
    req("POST", f"/payments/{co['order']['paymentId']}/fake-pay", token)


def ids(d: dict) -> set[int]:
    return {c["id"] for c in d.get("data", [])}


def main() -> int:
    print(f"Testing the members-only home against {BASE}\n")
    admin_phone, admin_password = cleanup.test_admin()
    s, d = req("POST", "/auth/login", json={"phone": admin_phone, "password": admin_password})
    admin = d["accessToken"]

    print("  -- Profiles --")
    groom = sign_up("Karthik Test")
    nri_bride = sign_up("Anusha Test")
    gov_bride = sign_up("Divya Test")
    second = sign_up("Harika Test")
    other_groom = sign_up("Ravi Test")
    gp = live_profile(groom, admin, {"name": "Karthik", "gender": "MALE", "nakshatram": "Rohini", "rasi": "Vrishabha"})
    nb = live_profile(
        nri_bride,
        admin,
        {
            "name": "Anusha",
            "gender": "FEMALE",
            "city": "Dallas",
            "country": "USA",
            "jobSector": "SOFTWARE",
            "nakshatram": "Hastham",
            "rasi": "Kanya",
            "horoscopePrivate": False,
        },
    )
    gb = live_profile(
        gov_bride, admin, {"name": "Divya", "gender": "FEMALE", "country": "India", "jobSector": "GOVERNMENT"}
    )
    sb = live_profile(second, admin, {"name": "Harika", "gender": "FEMALE", "maritalStatus": "DIVORCED"})
    og = live_profile(other_groom, admin, {"name": "Ravi", "gender": "MALE", "jobSector": "BUSINESS"})
    s, d = req("GET", "/me/profile", nri_bride)
    check(
        "country and job sector saved", d["profile"]["country"] == "USA" and d["profile"]["jobSector"] == "SOFTWARE", d
    )

    print("  -- Members only --")
    s, d = req("GET", "/browse/categories", groom)
    check("no plan: categories locked (403)", s == 403 and d["error"]["code"] == "MEMBERSHIP_REQUIRED", d)
    s, d = req("GET", "/me/membership", groom)
    check("no plan yet, nothing expired", d["active"] is None and d.get("expired") is None, d)
    pay(groom, "GOLD")
    s, d = req("GET", "/me/membership", groom)
    check(
        "Gold active for about 3 months",
        d["active"]["plan"]["code"] == "GOLD" and 85 <= d["active"]["daysLeft"] <= 92,
        d,
    )

    print("  -- Categories and listings --")
    s, cats = req("GET", "/browse/categories", groom)
    counts = {c["code"]: c["count"] for c in cats.get("data", [])}
    check(
        "13 categories with counts, looking for brides",
        s == 200 and len(counts) == 13 and cats["lookingFor"] == "BRIDE" and counts["NRI"] >= 1,
        cats,
    )
    s, d = req("GET", "/search?category=NRI&limit=100", groom)
    check("NRI lists the US bride, not the Indian one", nb in ids(d) and gb not in ids(d), ids(d))
    card = next((c for c in d["data"] if c["id"] == nb), {})
    check(
        "card says NRI · Dallas, USA", card.get("nri") and card.get("country") == "USA" and "NRI" in card["tags"], card
    )
    s, d = req("GET", "/search?category=NRI&country=UK&limit=100", groom)
    check("country chip: UK leaves out the US bride", nb not in ids(d), ids(d))
    s, d = req("GET", "/search?category=GOVERNMENT&limit=100", groom)
    check("Government category", gb in ids(d) and nb not in ids(d), ids(d))
    s, d = req("GET", "/search?category=SOFTWARE&limit=100", groom)
    check("Software category", nb in ids(d), ids(d))
    s, d = req("GET", "/search?category=SECOND_MARRIAGE&limit=100", groom)
    check("Second marriage category", sb in ids(d) and gb not in ids(d), ids(d))
    s, d = req("GET", "/search?category=DIVORCEE&limit=100", groom)
    check("Divorcee category", sb in ids(d), ids(d))
    s, d = req("GET", "/search?category=NEW&joined=today&limit=100", groom)
    check("Newly joined today", {nb, gb, sb} <= ids(d), ids(d))
    s, d = req("GET", "/search?withPhoto=true&sort=match&limit=100", groom)
    check("sorted by match, with photo", s == 200 and nb in ids(d), d)
    s, d = req("GET", "/search?limit=100", groom)
    check("default: brides only for a groom", og not in ids(d) and gp not in ids(d), ids(d))
    s, d = req("GET", "/search?lookingFor=GROOM&limit=100", groom)
    check("asking for grooms still shows only brides", og not in ids(d) and nb in ids(d), ids(d))
    s, d = req("GET", f"/matches/{og}", groom)
    check("a groom can't open another groom's profile", s == 404, d)
    s, d = req("PUT", f"/matches/{og}/shortlist", groom)
    check("a groom can't shortlist another groom", s == 404, d)
    with engine.connect() as c:
        sql = text("SELECT profile_id, id FROM profile_photos WHERE profile_id IN (:a, :b)")
        photo_of = dict(c.execute(sql, {"a": og, "b": nb}).tuples().all())
    auth = {"Authorization": f"Bearer {groom}"}
    r = client.get(f"/profiles/{nb}/photos/{photo_of[nb]}", headers=auth)
    check("a groom sees a bride's photo", r.status_code == 200 and r.content == samples.FACE, r.status_code)
    r = client.get(f"/profiles/{og}/photos/{photo_of[og]}", headers=auth)
    check("...but not another groom's photo (403)", r.status_code == 403, r.status_code)
    s, d = req("GET", "/search?category=HOROSCOPE&limit=100", groom)
    check("Horoscope match category answers", s == 200, d)

    print("  -- Who viewed my profile --")
    pay(nri_bride, "PLATINUM")
    s, d = req("GET", f"/matches/{gp}", nri_bride)
    check("bride opens the groom's profile", s == 200, d)
    req("GET", f"/matches/{gp}", nri_bride)
    s, d = req("GET", "/me/profile-views", groom)
    row = next((r for r in d.get("data", []) if r["profile"]["id"] == nb), None)
    check("groom sees she viewed twice", row is not None and row["times"] == 2, d)
    s, d = req("GET", "/me/notifications?page=1&limit=20", groom)
    viewed = [n for n in d["data"] if n["kind"] == "PROFILE_VIEWED"]
    check("one 'viewed your profile' alert, not two", len(viewed) == 1, viewed)
    s, d = req("GET", "/search?category=NRI&limit=100", groom)
    card = next((c for c in d["data"] if c["id"] == nb), {})
    check("a Platinum member's profile is Featured", card.get("featured") is True, card)
    s, d = req("GET", "/search?category=NRI&sort=views&limit=100", groom)
    check("most viewed sort answers", s == 200, d)

    print("  -- Horoscope file --")
    s, d = req("PUT", "/me/profile/horoscope", nri_bride, files={"file": ("h.txt", b"hello", "text/plain")})
    check("only a photo or PDF", s == 400, d)
    s, d = req("PUT", "/me/profile/horoscope", nri_bride, files={"file": ("h.pdf", PDF, "application/pdf")})
    check("PDF horoscope uploaded", s == 200 and d["profile"]["hasHoroscope"], d)
    s, v = req("GET", f"/matches/{nb}", groom)
    check(
        "a member sees the horoscope link",
        v.get("horoscopeUrl") == f"/api/v1/profiles/{nb}/horoscope",
        v.get("horoscopeUrl"),
    )
    r = client.get(f"/profiles/{nb}/horoscope", headers={"Authorization": f"Bearer {groom}"})
    check("...and can open it", r.status_code == 200 and r.content.startswith(b"%PDF"), r.status_code)
    r = client.get(f"/profiles/{nb}/horoscope", headers={"Authorization": f"Bearer {gov_bride}"})
    check("a non-member can't", r.status_code == 403, r.status_code)
    s, d = req("POST", f"/profiles/{nb}/horoscope/link", groom)
    check("the app gets a short-lived horoscope link", s == 200 and "?t=" in d.get("url", ""), d)
    if s == 200:
        r = httpx.get(d["url"], timeout=60)
        check("...which opens without a login header", r.status_code == 200 and r.content.startswith(b"%PDF"))
        r = httpx.get(d["url"].split("?t=")[0] + "?t=forged", timeout=60)
        check("a forged link is refused", r.status_code == 401, r.status_code)
    s, _ = req("POST", f"/profiles/{nb}/horoscope/link", gov_bride)
    check("a non-member gets no link", s == 403, s)
    s, d = req("DELETE", "/me/profile/horoscope", nri_bride)
    check("horoscope removed", s == 200 and not d["profile"]["hasHoroscope"], d)

    print("  -- Blocked profiles --")
    req("POST", f"/matches/{gb}/block", groom, json={"reason": "Not interested"})
    s, d = req("GET", "/me/blocked", groom)
    check("blocked list", [b["profileId"] for b in d["data"]] == [gb], d)
    s, d = req("GET", "/search?category=GOVERNMENT&limit=100", groom)
    check("blocked profile hidden from listings", gb not in ids(d), ids(d))
    s, d = req("DELETE", f"/matches/{gb}/block", groom)
    s, d2 = req("GET", "/search?category=GOVERNMENT&limit=100", groom)
    check("unblock brings her back", s == 200 and gb in ids(d2), ids(d2))

    print("  -- Expiry and renew --")
    with engine.begin() as c:
        c.execute(
            text(
                "UPDATE memberships SET ends_at = now() - interval '1 day' WHERE user_id ="
                " (SELECT user_id FROM customer_profiles WHERE id = :p) AND status = 'ACTIVE'"
            ),
            {"p": gp},
        )
    s, d = req("GET", "/search", groom)
    check("expired plan: locked again", s == 403 and d["error"]["code"] == "MEMBERSHIP_REQUIRED", d)
    s, d = req("GET", "/me/membership", groom)
    check(
        "renew screen knows the old plan",
        d["active"] is None and d["expired"]["plan"]["code"] == "GOLD" and d["expired"]["endedAt"],
        d,
    )
    pay(groom, "GOLD")
    s, d = req("GET", "/search", groom)
    check("renewed: unlocked", s == 200, d)

    print("  -- Notification settings and Get alerts --")
    s, d = req("GET", "/me/alerts", groom)
    check("settings start all on, no categories", s == 200 and d["interests"] and d["categories"] == [], d)
    s, d = req("PATCH", "/me/alerts", groom, json={"categories": ["NRI", "NRI", "GOVERNMENT"], "profileViews": False})
    check(
        "follow NRI + Government (duplicates dropped), views off",
        s == 200 and d["categories"] == ["NRI", "GOVERNMENT"] and not d["profileViews"] and d["newMatches"],
        d,
    )
    s, d = req("PATCH", "/me/alerts", groom, json={"categories": ["HOROSCOPE"]})
    check("a category that can't be followed is refused (400)", s == 400, d)
    req("PATCH", "/me/alerts", other_groom, json={"categories": ["NRI"]})  # follows too, but has no plan

    def new_match_alerts(token: str) -> int:
        _, n = req("GET", "/me/notifications?limit=100", token)
        return sum(1 for x in n.get("data", []) if x["kind"] == "NEW_MATCH")

    live_profile(sign_up("Lasya Test"), admin, {"name": "Lasya", "gender": "FEMALE", "city": "London", "country": "UK"})
    check("a new NRI bride: the following member is told", new_match_alerts(groom) == 1, new_match_alerts(groom))
    check("...a follower without a plan isn't", new_match_alerts(other_groom) == 0)
    live_profile(sign_up("Ramya Test"), admin, {"name": "Ramya", "gender": "FEMALE", "jobSector": "BUSINESS"})
    check("a bride outside the followed categories: no alert", new_match_alerts(groom) == 1)
    req("PATCH", "/me/alerts", groom, json={"newMatches": False})
    live_profile(sign_up("Sneha Test"), admin, {"name": "Sneha", "gender": "FEMALE", "country": "Canada"})
    check("new-match alerts switched off: no alert", new_match_alerts(groom) == 1)

    print("  -- Every religion and community --")
    ayesha = sign_up("Ayesha Test")
    ab = live_profile(
        ayesha,
        admin,
        {
            "name": "Ayesha",
            "gender": "FEMALE",
            "religion": "MUSLIM",
            "caste": "Sunni",
            "motherTongue": "Urdu",
            "city": "Mumbai",
            "state": "Maharashtra",
            "country": "India",
            "prefReligions": "MUSLIM",
            "prefMotherTongues": "Urdu, Hindi",
        },
    )
    s, d = req("GET", "/me/profile", ayesha)
    p = d.get("profile", {})
    check(
        "state and religion / mother-tongue preferences saved",
        [p.get(k) for k in ("state", "prefReligions", "prefMotherTongues")] == ["Maharashtra", "MUSLIM", "Urdu, Hindi"],
        p,
    )
    s, d = req("GET", "/search?religions=MUSLIM&limit=100", groom)
    check("religion filter: Muslim lists Ayesha, not the Hindu bride", ab in ids(d) and gb not in ids(d), ids(d))
    s, d = req("GET", "/search?religions=HINDU&limit=100", groom)
    check("religion filter: Hindu leaves out Ayesha", ab not in ids(d) and gb in ids(d), ids(d))
    s, d = req("GET", "/search?motherTongues=urdu,Marathi&limit=100", groom)
    check("mother tongue filter (any case)", ab in ids(d) and gb not in ids(d), ids(d))
    s, d = req("GET", "/search?locations=Maharashtra&limit=100", groom)
    card = next((c for c in d.get("data", []) if c["id"] == ab), {})
    check("location filter matches the state", ab in ids(d) and gb not in ids(d) and card.get("state") == "Maharashtra")
    s, d = req("GET", "/search?communities=Sunni&religions=MUSLIM,JAIN&limit=100", groom)
    check("community filter works for any community", ab in ids(d) and gb not in ids(d), ids(d))
    all_religions = "HINDU MUSLIM CHRISTIAN SIKH JAIN BUDDHIST PARSI JEWISH NO_RELIGION OTHERS".split()
    saved = [req("PATCH", "/me/profile", ayesha, json={"religion": r})[0] for r in all_religions]
    check("all 10 religions can be saved", saved == [200] * 10, saved)
    s, d = req("PATCH", "/me/profile", ayesha, json={"religion": "ATLANTEAN"})
    check("an unknown religion is refused", s == 400 and d["error"]["details"][0]["field"] == "religion", d)

    print("  -- Delete with a reason --")
    s, d = req("DELETE", "/me?reason=FOUND_MATCH", second)
    check("delete account with a reason", s == 204, d)
    s, d = req("DELETE", "/me?reason=BAD", second)
    check("an unknown reason is refused", s in (400, 422), d)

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
