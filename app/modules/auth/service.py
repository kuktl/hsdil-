from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import bad_request, forbidden, unauthorized
from app.logger import log, mask_phone
from app.models import RefreshToken, User, utcnow
from app.modules.auth.schemas import LoginIn, PublicUser, SessionOut, TokensOut
from app.security import (
    DUMMY_HASH,
    check_password,
    create_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
)


def issue_session(db: Session, user: User) -> TokensOut:
    user.last_active_at = utcnow()
    refresh_token = new_refresh_token()
    expires_at = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_DAYS)
    db.add(RefreshToken(user_id=user.id, token_hash=hash_token(refresh_token), expires_at=expires_at))
    db.commit()
    return TokensOut(
        access_token=create_access_token(user.id, user.role, user.must_change_password),
        refresh_token=refresh_token,
        refresh_token_expires_at=expires_at,
    )


def login(db: Session, data: LoginIn) -> SessionOut:
    user = db.scalar(select(User).where(User.phone == data.phone))
    # Always verify a hash so unknown phones can't be detected by timing.
    has_password = user is not None and user.password_hash is not None
    password_ok = check_password(data.password, user.password_hash if has_password else DUMMY_HASH)
    if not has_password or not password_ok:
        reason = (
            "wrong password" if has_password else ("account uses OTP login" if user else "no account with this phone")
        )
        log.warn("AUTH", f"Password login failed for {mask_phone(data.phone)}: {reason}")
        raise unauthorized("Phone number or password is incorrect")
    if user.role != "ADMIN":
        raise forbidden("Please log in with an OTP code")
    if user.status != "ACTIVE":
        log.warn("AUTH", f"Blocked account tried to log in: {user.name} (user #{user.id})")
        raise forbidden("This account has been blocked. Contact Haldi Matrimony support.")

    log.success("AUTH", f"Login successful: {user.name} ({user.role}, user #{user.id})")
    tokens = issue_session(db, user)
    return SessionOut(user=PublicUser.model_validate(user), **tokens.model_dump())


def refresh(db: Session, token: str) -> SessionOut:
    found = db.execute(
        select(RefreshToken, User)
        .join(User, User.id == RefreshToken.user_id)
        .where(RefreshToken.token_hash == hash_token(token))
    ).first()
    if found is None:
        raise unauthorized("Session not found. Please log in again.")
    row, user = found
    if row.revoked_at is not None:
        if row.revoked_reason in (None, "ROTATED"):
            log.warn(
                "AUTH",
                f"An already-used session token was sent again for user #{row.user_id}. "
                "It may have been copied, so logging them out on every phone.",
            )
            revoke_all_for_user(db, row.user_id, "REUSE_DETECTED")
            raise unauthorized("Session was already used. Please log in again.")
        log.info(
            "AUTH",
            f"Old session sent for user #{row.user_id} "
            f"(ended because: {row.revoked_reason.lower().replace('_', ' ')})",
        )
        raise unauthorized("Session ended. Please log in again.")
    if row.expires_at < utcnow():
        raise unauthorized("Session expired. Please log in again.")

    if user.status != "ACTIVE":
        raise forbidden("This account is not active")

    # Conditional update so only one of two concurrent refreshes succeeds.
    result = db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == row.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason="ROTATED")
    )
    if result.rowcount == 0:
        db.rollback()
        raise unauthorized("Session was already used. Please log in again.")

    log.info("AUTH", f"Session refreshed for user #{user.id} (new tokens issued)")
    tokens = issue_session(db, user)  # commits the rotation and the new token together
    return SessionOut(user=PublicUser.model_validate(user), **tokens.model_dump())


def logout(db: Session, token: str) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(token), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason="LOGOUT")
    )
    db.commit()
    log.info("AUTH", "User logged out (session closed)")


def change_password(db: Session, user_id: int, current_password: str, new_password: str) -> TokensOut:
    user = db.get(User, user_id)
    if user is None or user.status != "ACTIVE":
        raise forbidden("This account is not active")
    if user.password_hash is None:
        raise bad_request("This account logs in with an OTP code and has no password")

    # 400 rather than 401, so clients don't treat it as an expired session.
    if not check_password(current_password, user.password_hash):
        log.warn("AUTH", f"Password change refused for user #{user.id}: current password is wrong")
        raise bad_request(
            "Some fields are invalid", [{"field": "currentPassword", "message": "Current password is incorrect"}]
        )
    if current_password == new_password:
        raise bad_request(
            "Some fields are invalid",
            [{"field": "newPassword", "message": "New password must be different from the current one"}],
        )

    tokens = set_new_password(db, user, new_password, "PASSWORD_CHANGED")
    log.success("AUTH", f"Password changed for {user.name} ({user.role}, user #{user.id}); other sessions ended")
    return tokens


def set_new_password(db: Session, user: User, new_password: str, reason: str) -> TokensOut:
    """Save the password, end every other session, and log in on this device."""
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    revoke_all_for_user(db, user.id, reason)
    return issue_session(db, user)


def revoke_all_for_user(db: Session, user_id: int, reason: str) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason)
    )
    db.commit()
