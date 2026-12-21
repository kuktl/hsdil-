"""Create the first admin account from SEED_ADMIN_* in .env. Idempotent.

python -m scripts.seed_admin
"""

import os
import sys

from dotenv import load_dotenv
from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.modules.users.service import create_user


def main() -> int:
    load_dotenv()
    name = os.getenv("SEED_ADMIN_NAME")
    phone = os.getenv("SEED_ADMIN_PHONE")
    password = os.getenv("SEED_ADMIN_PASSWORD")
    if not (name and phone and password):
        print("Set SEED_ADMIN_NAME, SEED_ADMIN_PHONE and SEED_ADMIN_PASSWORD in .env")
        return 1
    if len(password) < 8:
        print("SEED_ADMIN_PASSWORD must be at least 8 characters")
        return 1

    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.phone == phone))
        if existing:
            print(f"An account with phone {phone} already exists (role: {existing.role}). Nothing to do.")
            return 0
        admin = create_user(db, role="ADMIN", name=name, phone=phone, password=password)
        admin.must_change_password = True  # the password sits in .env, so it can't stay
        db.commit()
        print(f"Admin created: id {admin.id}, phone {admin.phone}. They choose their own password at first login.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
