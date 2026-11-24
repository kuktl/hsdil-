from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import conflict, not_found
from app.models import User, Wallet
from app.modules.profiles.service import link_or_create_for_customer
from app.security import hash_password
from app.utils import is_duplicate_error


def create_user(
    db: Session,
    *,
    role: str,
    name: str,
    phone: str,
    password: str | None = None,
    email: str | None = None,
    created_by_id: int | None = None,
) -> User:
    """Create a user with a wallet (mediator) or profile (customer) in one transaction.

    Only admins have a password; customers and mediators log in with OTP.
    """
    if db.scalar(select(User.id).where(User.phone == phone)):
        raise conflict("An account with this phone number already exists")

    user = User(
        role=role,
        name=name,
        phone=phone,
        email=email,
        password_hash=hash_password(password) if password else None,
        created_by_id=created_by_id,
    )
    try:
        db.add(user)
        db.flush()
        if role == "MEDIATOR":
            db.add(Wallet(user_id=user.id))
        elif role == "CUSTOMER":
            link_or_create_for_customer(db, user)
        db.commit()
    except IntegrityError as e:
        db.rollback()
        if is_duplicate_error(e):  # concurrent sign-up with the same phone or email
            raise conflict("An account with this phone number or email already exists") from None
        raise
    db.refresh(user)
    return user


def get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise not_found("User not found")
    return user
