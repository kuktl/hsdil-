from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, forget_admin, require_auth, require_role
from app.errors import bad_request, conflict, not_found
from app.logger import log, mask_phone
from app.models import Device, Notification, OtpCode, User, Wallet, utcnow
from app.modules.auth.schemas import PublicUser
from app.modules.auth.service import revoke_all_for_user
from app.modules.common import CamelModel
from app.modules.membership.service import active_membership
from app.modules.partners.service import get_partner, partner_code
from app.modules.profiles.service import summary as profile_summary
from app.modules.users.deletion import blockers, delete_account
from app.modules.users.schemas import (
    AdminList,
    CreateAdminIn,
    CreateMediatorIn,
    MediatorList,
    MediatorRow,
    MembershipBadge,
    MeOut,
    PartnerBadge,
    ProfileOut,
    ResetPasswordIn,
    StatusIn,
    UserOut,
    WalletOut,
)
from app.modules.users.service import create_user, get_user
from app.security import hash_password
from app.utils import Page, pagination

router = APIRouter(tags=["Account"])


@router.get(
    "/me",
    response_model=MeOut,
    response_model_exclude_unset=True,
    summary="Current user, with wallet or profile summary",
)
def me(current: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    user = get_user(db, current.id)
    result = MeOut(user=PublicUser.model_validate(user))
    if user.role == "MEDIATOR":
        wallet = db.scalar(select(Wallet).where(Wallet.user_id == user.id))
        result.wallet = WalletOut(balance=wallet.balance if wallet else Decimal("0.00"))
        pp = get_partner(db, user)
        db.commit()
        result.partner = PartnerBadge(kyc_status=pp.kyc_status, partner_code=partner_code(user.id))
    if user.role == "CUSTOMER":
        profile = profile_summary(db, user.id)
        result.profile = ProfileOut.model_validate(profile) if profile else None
        current = active_membership(db, user.id)
        result.membership = (
            MembershipBadge(plan_code=current[1].code, plan_name=current[1].name, ends_at=current[0].ends_at)
            if current
            else None
        )
    return result


class DeletionCheck(CamelModel):
    can_delete: bool
    reasons: list[str]


@router.get("/me/deletion", response_model=DeletionCheck, summary="Can I delete my account now? (reasons if not)")
def deletion_check(current: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    reasons = blockers(db, get_user(db, current.id))
    return {"can_delete": not reasons, "reasons": reasons}


@router.delete(
    "/me",
    status_code=204,
    summary="Delete my account (409 if Haldi still owes the mediator money)",
    description="Erases the profile, photos, ID proof and bank details and logs out everywhere. "
    "Payments and earnings stay, anonymised, for tax records.",
)
def delete_me(
    reason: Literal["FOUND_MATCH", "NO_MATCHES", "PRIVACY", "OTHER"] | None = Query(
        None, description="Why they're leaving (asked on the delete screen)"
    ),
    current: CurrentUser = Depends(require_auth),
    db: Session = Depends(get_db),
):
    delete_account(db, current.id, "in the app" + (f" (reason: {reason})" if reason else ""))


admin_router = APIRouter(prefix="/admin", tags=["Admin: Mediators"])


@admin_router.post("/mediators", status_code=201, response_model=UserOut, summary="Create a mediator account")
def create_mediator(
    data: CreateMediatorIn, admin: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)
):
    user = create_user(db, role="MEDIATOR", name=data.name, phone=data.phone, email=data.email, created_by_id=admin.id)
    log.success(
        "USERS", f"Admin #{admin.id} created mediator {user.name} (user #{user.id}, phone {mask_phone(user.phone)})"
    )
    return UserOut(user=PublicUser.model_validate(user))


@admin_router.get("/mediators", response_model=MediatorList, summary="List mediators with wallet balances")
def list_mediators(
    page: Page = Depends(pagination), _: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)
):
    rows = (
        db.execute(
            select(
                User.id,
                User.name,
                User.phone,
                User.email,
                User.status,
                User.created_at,
                Wallet.balance.label("wallet_balance"),
            )
            .outerjoin(Wallet, Wallet.user_id == User.id)
            .where(User.role == "MEDIATOR")
            .order_by(User.created_at.desc(), User.id.desc())
            .limit(page.limit)
            .offset(page.offset)
        )
        .mappings()
        .all()
    )
    total = db.scalar(select(func.count()).select_from(User).where(User.role == "MEDIATOR")) or 0
    return MediatorList(
        data=[MediatorRow.model_validate(dict(r)) for r in rows], page=page.page, limit=page.limit, total=total
    )


@admin_router.patch(
    "/users/{id}/status", response_model=UserOut, summary="Block or unblock a user (blocking logs them out everywhere)"
)
def set_status(
    id: int, data: StatusIn, admin: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)
):
    if id == admin.id:
        raise bad_request("You can't change your own status")
    target = db.get(User, id)
    if target is None:
        raise not_found("User not found")
    if target.role == "ADMIN":
        raise bad_request("Admin accounts can't be blocked here")

    target.status = data.status
    db.commit()
    if data.status == "BLOCKED":
        revoke_all_for_user(db, id, "BLOCKED")
    action = "BLOCKED" if data.status == "BLOCKED" else "unblocked"
    log.info("USERS", f"Admin #{admin.id} {action} {target.name} ({target.role}, user #{id})")
    db.refresh(target)
    return UserOut(user=PublicUser.model_validate(target))


@admin_router.delete(
    "/users/{id}",
    status_code=204,
    summary="Delete a customer's or mediator's account (same as them deleting it in the app)",
    description="Erases the profile, photos, ID proof and bank details and logs them out everywhere. "
    "Payments and earnings stay, anonymised, for tax records. 409 if Haldi still owes a mediator money.",
)
def admin_delete_user(id: int, admin: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)):
    target = db.get(User, id)
    if target is None or target.deleted_at is not None:
        raise not_found("User not found")
    if target.role == "ADMIN":
        raise bad_request("Admin accounts can't be deleted here")
    if reasons := blockers(db, target):
        # The messages are written for the account holder; say who they're about.
        raise conflict(f"{target.name}: {reasons[0]}")
    delete_account(db, id, f"by Admin #{admin.id}")


admins_router = APIRouter(prefix="/admin/admins", tags=["Admin: Admins"])


@admins_router.get("", response_model=AdminList, summary="Everyone who can log in to the dashboard")
def list_admins(_: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).where(User.role == "ADMIN", User.deleted_at.is_(None)).order_by(User.id))
    return {"data": [PublicUser.model_validate(u) for u in rows]}


@admins_router.post(
    "",
    status_code=201,
    response_model=UserOut,
    summary="Add an admin (they log in with this phone and password, then must choose their own)",
    responses={409: {"description": "That phone number already has an account"}},
)
def create_admin(
    data: CreateAdminIn, admin: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)
):
    user = create_user(
        db,
        role="ADMIN",
        name=data.name,
        phone=data.phone,
        email=data.email,
        password=data.password,
        created_by_id=admin.id,
    )
    user.must_change_password = True
    db.commit()
    log.success("USERS", f"Admin #{admin.id} added admin {user.name} (user #{user.id}, phone {mask_phone(user.phone)})")
    return UserOut(user=PublicUser.model_validate(user))


@admins_router.patch(
    "/{id}/status",
    response_model=UserOut,
    summary="Remove or restore another admin's access (removing logs them out everywhere)",
    responses={400: {"description": "You can't remove your own access"}},
)
def set_admin_status(
    id: int, data: StatusIn, admin: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)
):
    if id == admin.id:
        raise bad_request("You can't remove your own access")
    target = db.get(User, id)
    if target is None or target.role != "ADMIN" or target.deleted_at is not None:
        raise not_found("Admin not found")
    target.status = data.status
    db.commit()
    forget_admin(id)
    if data.status == "BLOCKED":
        revoke_all_for_user(db, id, "BLOCKED")
    action = "removed the access of" if data.status == "BLOCKED" else "restored the access of"
    log.info("USERS", f"Admin #{admin.id} {action} admin {target.name} (user #{id})")
    db.refresh(target)
    return UserOut(user=PublicUser.model_validate(target))


@admins_router.delete(
    "/{id}",
    status_code=204,
    summary="Delete an admin whose access was already removed",
    description="Their name, phone and email are wiped and the phone number is freed. The record is kept anonymised, "
    "because past approvals and payouts point at it.",
    responses={400: {"description": "Remove their access first"}},
)
def delete_admin(id: int, admin: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)):
    if id == admin.id:
        raise bad_request("You can't delete yourself")
    target = db.scalar(select(User).where(User.id == id).with_for_update())
    if target is None or target.role != "ADMIN" or target.deleted_at is not None:
        raise not_found("Admin not found")
    if target.status == "ACTIVE":
        raise bad_request("Remove their access first, then delete them")
    name, old_phone = target.name, target.phone
    for model in (Device, Notification):
        db.execute(delete(model).where(model.user_id == id))
    db.execute(delete(OtpCode).where(OtpCode.phone == old_phone))
    target.name = "Deleted admin"
    target.phone = f"D{id}"  # not a phone number, so it can never match a login
    target.email = None
    target.password_hash = None
    target.deleted_at = utcnow()
    db.commit()
    revoke_all_for_user(db, id, "DELETED")
    forget_admin(id)
    log.info("USERS", f"Admin #{admin.id} deleted admin {name} (user #{id}, phone {mask_phone(old_phone)})")


@admins_router.post(
    "/{id}/password",
    response_model=UserOut,
    summary="Give another admin a temporary password (for a forgotten password)",
    description="Logs them out everywhere. They log in with the temporary password and must choose their own.",
    responses={400: {"description": "Use Change password for your own password"}},
)
def reset_admin_password(
    id: int, data: ResetPasswordIn, admin: CurrentUser = Depends(require_role("ADMIN")), db: Session = Depends(get_db)
):
    if id == admin.id:
        raise bad_request("Use Change my password for your own password")
    target = db.get(User, id)
    if target is None or target.role != "ADMIN" or target.deleted_at is not None:
        raise not_found("Admin not found")
    target.password_hash = hash_password(data.password)
    target.must_change_password = True
    revoke_all_for_user(db, id, "PASSWORD_RESET")
    db.commit()
    log.info("USERS", f"Admin #{admin.id} gave admin {target.name} (user #{id}) a temporary password")
    db.refresh(target)
    return UserOut(user=PublicUser.model_validate(target))
