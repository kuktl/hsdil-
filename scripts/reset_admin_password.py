"""Emergency only: give an admin a new temporary password from the server's command line.

For when nobody can log in to the dashboard (the only admin forgot their password). Otherwise
use the dashboard: Admins & password > Reset password. Needs the server's database settings.

    python -m scripts.reset_admin_password 9876500000

Prints a random temporary password. The admin logs in with it and must choose their own; if
their access had been removed, it is given back. All their other sessions are logged out.
"""

import secrets
import sys

from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.modules.auth.service import revoke_all_for_user
from app.security import hash_password


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    phone = sys.argv[1].strip().removeprefix("+91")
    with SessionLocal() as db:
        admin = db.scalar(select(User).where(User.phone == phone, User.role == "ADMIN", User.deleted_at.is_(None)))
        if admin is None:
            print(f"No admin with phone {phone}.")
            return 1
        temporary = secrets.token_urlsafe(9)
        admin.password_hash = hash_password(temporary)
        admin.must_change_password = True
        admin.status = "ACTIVE"
        revoke_all_for_user(db, admin.id, "PASSWORD_RESET")
        db.commit()
        print(f"Temporary password for {admin.name} ({phone}): {temporary}")
        print("Tell them privately. They must choose their own password after logging in.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
