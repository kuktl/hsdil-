"""Deleting an account (required by Apple and Google).

The user row is kept but anonymised, because memberships, payments, the partner ledger and
payouts point at it and must stay for tax records. Everything personal goes: name, phone,
email, the matrimony profile and its photos, interests, shortlists, ID proof and bank details.
The phone number is freed, so the same person can sign up again later as a new account.
"""

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.errors import conflict, forbidden
from app.integrations import storage
from app.logger import log, mask_phone
from app.models import (
    ContactView,
    CustomerProfile,
    Device,
    Interest,
    Notification,
    OtpCode,
    PartnerCoupon,
    PartnerProfile,
    Payout,
    ProfileBlock,
    ProfilePhoto,
    Shortlist,
    User,
    Wallet,
    utcnow,
)
from app.modules.auth.service import revoke_all_for_user
from app.modules.partners.service import withdrawable


def blockers(db: Session, user: User) -> list[str]:
    """Reasons the account can't be deleted yet (money Haldi still owes the person)."""
    reasons = []
    if user.role != "MEDIATOR":
        return reasons
    if withdrawable(db, user.id) > 0:
        reasons.append("You have earnings waiting. Ask for a payout first, then delete your account.")
    if db.scalar(select(Payout.id).where(Payout.mediator_id == user.id, Payout.status == "REQUESTED").limit(1)):
        reasons.append("A payout is still being processed. You can delete your account once it's paid.")
    wallet = db.scalar(select(Wallet.balance).where(Wallet.user_id == user.id))
    if wallet and wallet > 0:
        reasons.append("Your wallet still has money in it. Contact Haldi support to get it back first.")
    return reasons


def delete_account(db: Session, user_id: int, how: str) -> None:
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None or user.deleted_at is not None:
        return
    if user.role == "ADMIN":
        raise forbidden("Admin accounts can't be deleted here")
    if reasons := blockers(db, user):
        raise conflict(reasons[0])

    old_phone = user.phone
    files: list[str] = []

    profile = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == user.id))
    if profile is not None:
        files += db.scalars(select(ProfilePhoto.storage_key).where(ProfilePhoto.profile_id == profile.id)).all()
        if profile.horoscope_key:
            files.append(profile.horoscope_key)
        db.delete(profile)  # photos, interests received, shortlists and blocks of it go with it

    pp = db.get(PartnerProfile, user.id)
    if pp is not None:
        files += [k for k in (pp.id_proof_key, pp.id_proof_back_key) if k]
        db.delete(pp)

    db.execute(delete(Interest).where(Interest.from_user_id == user.id))
    for model in (Shortlist, ContactView, ProfileBlock, Device, Notification):
        db.execute(delete(model).where(model.user_id == user.id))
    db.execute(delete(OtpCode).where(OtpCode.phone == old_phone))

    # Printed cards still in the mediator's hand can no longer be used; cards already given to
    # a family stay valid, because the family may have paid for them.
    now = utcnow()
    db.execute(
        update(PartnerCoupon)
        .where(
            PartnerCoupon.mediator_id == user.id, PartnerCoupon.status == "AVAILABLE", PartnerCoupon.expires_at > now
        )
        .values(expires_at=now)
    )

    user.name = "Deleted user"
    user.phone = f"D{user.id}"  # not a phone number, so it can never match a login
    user.email = None
    user.password_hash = None
    user.status = "BLOCKED"
    user.deleted_at = now
    db.commit()
    revoke_all_for_user(db, user.id, "DELETED")

    for key in files:
        try:
            storage.delete(key)
        except Exception as e:  # the account is already deleted; a leftover file is logged, not fatal
            log.warn("ACCOUNT", f"Couldn't delete file {key}: {e}")
    log.info("ACCOUNT", f"{user.role.title()} #{user.id} ({mask_phone(old_phone)}) account was deleted {how}")
