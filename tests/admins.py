"""End-to-end checks for dashboard admins: adding one, the first-login password rule, resetting a
forgotten password, removing access, and the emergency reset script.

Requires a running server:  python -m tests.admins
"""

import contextlib
import os
import random
import subprocess
import sys

import httpx
from dotenv import load_dotenv
from sqlalchemy import text

from tests import cleanup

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
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = client.request(method, path, headers=headers, **kw)
    return r.status_code, (r.json() if r.content else {})


def login(phone: str, password: str):
    return req("POST", "/auth/login", json={"phone": phone, "password": password})


def reset(phone: str, code: str, new_password: str):
    return req("POST", "/auth/password/reset", json={"phone": phone, "code": code, "newPassword": new_password})


def main() -> int:
    print(f"Testing dashboard admins against {BASE}\n")
    me_phone, me_password = cleanup.test_admin()
    s, d = login(me_phone, me_password)
    me = d["accessToken"]
    check("existing admin logs in and isn't asked to change password", s == 200 and not d["user"]["mustChangePassword"])

    print("  -- Adding an admin --")
    new_phone = "9" + str(random.randint(100000000, 999999999))
    s, d = req(
        "POST",
        "/admin/admins",
        me,
        json={"name": cleanup.TEST_ADMIN_NAME, "phone": new_phone, "password": "Temporary2026"},
    )
    new_id = d.get("user", {}).get("id")
    check("admin added", s == 201 and new_id, d)
    check("new admin must choose their own password", d.get("user", {}).get("mustChangePassword") is True, d)

    s, d = login(new_phone, "Temporary2026")
    check("new admin logs in with the temporary password", s == 200 and d["user"]["mustChangePassword"], d)
    temp = d["accessToken"]
    s, d = req("GET", "/admin/admins", temp)
    check("...but can't use the dashboard yet", s == 403 and d["error"]["code"] == "PASSWORD_CHANGE_REQUIRED", d)
    s, d = req(
        "POST", "/auth/change-password", temp, json={"currentPassword": "Temporary2026", "newPassword": "Temporary2026"}
    )
    check("can't keep the temporary password", s == 400, d)
    s, d = req(
        "POST", "/auth/change-password", temp, json={"currentPassword": "Temporary2026", "newPassword": "MyOwnPass2026"}
    )
    check("chooses their own password", s == 200 and d.get("accessToken"), d)
    own, own_refresh = d["accessToken"], d["refreshToken"]
    s, _ = req("GET", "/admin/admins", own)
    check("now the dashboard works", s == 200)
    s, d = login(new_phone, "MyOwnPass2026")
    check(
        "logs in with their own password, no longer asked to change",
        s == 200 and not d["user"]["mustChangePassword"],
        d,
    )
    s, _ = login(new_phone, "Temporary2026")
    check("temporary password no longer works", s == 401)

    print("  -- Forgotten password: another admin resets it --")
    s, d = req("POST", f"/admin/admins/{new_id}/password", me, json={"password": "short"})
    check("temporary password must be at least 8 characters", s == 400, d)
    s, d = req("POST", f"/admin/admins/{new_id}/password", me, json={"password": "ResetTemp2026"})
    check("admin gives a temporary password", s == 200 and d["user"]["mustChangePassword"], d)
    s, _ = req("POST", "/auth/refresh", json={"refreshToken": own_refresh})
    check("their other sessions are logged out (can't refresh)", s == 401)
    s, _ = login(new_phone, "MyOwnPass2026")
    check("their old password no longer works", s == 401)
    s, d = login(new_phone, "ResetTemp2026")
    check("they log in with the temporary password and must change it", s == 200 and d["user"]["mustChangePassword"], d)
    s, d = req("POST", f"/admin/admins/{me_id(me)}/password", me, json={"password": "ResetTemp2026"})
    check("can't reset your own password this way", s == 400, d)
    s, d = req("POST", "/admin/admins/999999999/password", me, json={"password": "ResetTemp2026"})
    check("unknown admin: 404", s == 404, d)

    print("  -- Forgot password on the login page (SMS code) --")
    s, d = req("POST", "/auth/password/forgot", json={"phone": new_phone})
    check("code sent to an admin, never shown", s == 200 and d["sent"] and "devCode" not in d, d)
    stranger = "9" + str(random.randint(100000000, 999999999))
    s, d2 = req("POST", "/auth/password/forgot", json={"phone": stranger})
    check("same answer for a number that isn't an admin", s == 200 and d2 == d, d2)
    _known_code(new_phone, "424242")
    s, d = reset(new_phone, "111111", "ForgotNew2026")
    check("wrong code refused", s == 400 and "Incorrect code" in d["error"]["message"], d)
    s, d = reset(new_phone, "424242", "short")
    check("new password must be at least 8 characters", s == 400, d)
    s, d = reset(new_phone, "424242", "ForgotNew2026")
    check(
        "right code: new password saved and logged in",
        s == 200 and d.get("accessToken") and d["user"]["mustChangePassword"] is False,
        d,
    )
    s, _ = login(new_phone, "ResetTemp2026")
    check("old password no longer works", s == 401)
    s, _ = login(new_phone, "ForgotNew2026")
    check("new password works", s == 200)
    s, d = reset(new_phone, "424242", "Again2026xx")
    check("a used code can't be used again", s == 400, d)
    _known_code(stranger, "515151")
    s, d = reset(stranger, "515151", "Stranger2026")
    check("a number that isn't an admin can't reset", s == 400, d)
    _forget_codes(new_phone, stranger)

    print("  -- Removing access --")
    s, _ = req("PATCH", f"/admin/admins/{new_id}/status", me, json={"status": "BLOCKED"})
    check("access removed", s == 200)
    s, _ = login(new_phone, "ForgotNew2026")
    check("removed admin can't log in", s == 403)

    print("  -- Emergency reset from the server (nobody can log in) --")
    r = subprocess.run(
        [sys.executable, "-m", "scripts.reset_admin_password", new_phone],
        capture_output=True, text=True, env={**os.environ, "NO_COLOR": "1"},
    )  # fmt: skip
    temporary = r.stdout.split(": ", 1)[1].split()[0] if r.returncode == 0 and ": " in r.stdout else ""
    check("script prints a temporary password", r.returncode == 0 and len(temporary) >= 8, r.stdout + r.stderr)
    s, d = login(new_phone, temporary)
    check("admin can log in again and must choose a password", s == 200 and d["user"]["mustChangePassword"], d)
    r = subprocess.run(
        [sys.executable, "-m", "scripts.reset_admin_password", "9000000001"], capture_output=True, text=True
    )
    check("script refuses a number that isn't an admin", r.returncode == 1)

    print("  -- Deleting an admin --")
    req("PATCH", f"/admin/admins/{new_id}/status", me, json={"status": "ACTIVE"})
    s, d = req("DELETE", f"/admin/admins/{new_id}", me)
    check("an admin with access can't be deleted", s == 400 and "Remove their access first" in d["error"]["message"], d)
    s, d = req("DELETE", f"/admin/admins/{me_id(me)}", me)
    check("can't delete yourself", s == 400, d)
    req("PATCH", f"/admin/admins/{new_id}/status", me, json={"status": "BLOCKED"})
    s, _ = req("DELETE", f"/admin/admins/{new_id}", me)
    check("removed admin deleted", s == 204)
    s, d = req("GET", "/admin/admins", me)
    check("no longer in the admin list", s == 200 and all(a["id"] != new_id for a in d["data"]), d)
    s, _ = login(new_phone, temporary)
    check("deleted admin can't log in", s in (401, 403))
    s, d = req("DELETE", f"/admin/admins/{new_id}", me)
    check("deleting again: 404", s == 404, d)
    again = {"name": cleanup.TEST_ADMIN_NAME, "phone": new_phone, "password": "Temporary2026"}
    s, d = req("POST", "/admin/admins", me, json=again)
    check("their phone number can be added again", s == 201, d)

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


def _known_code(phone: str, code: str) -> None:
    """Stands in for reading the SMS: adds a code we know as the newest one for this number."""
    from app.database import engine
    from app.security import hash_otp

    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO otp_codes (phone, code_hash, attempts, expires_at, created_at)"
                " VALUES (:p, :h, 0, timezone('utc', now()) + interval '5 minutes', timezone('utc', now()))"
            ),
            {"p": phone, "h": hash_otp(phone, code)},
        )


def _forget_codes(*phones: str) -> None:
    from app.database import engine

    with engine.begin() as c:
        c.execute(text("DELETE FROM otp_codes WHERE phone = ANY(:p)"), {"p": list(phones)})


def me_id(token: str) -> int:
    s, d = req("GET", "/me", token)
    return d["user"]["id"] if s == 200 else 0


if __name__ == "__main__":
    marker = cleanup.start()
    try:
        sys.exit(main())
    except httpx.ConnectError:
        print("Could not reach the server. Is it running? (python local.py)")
        sys.exit(1)
    finally:
        cleanup.since(marker)
