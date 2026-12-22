from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.integrations import push
from app.models import AlertSettings, CustomerProfile, Device, Membership, Notification, User, utcnow

# Which setting (alert_settings column) decides whether a kind of notification goes to the phone.
# Kinds not listed are about the account itself (plan, payments, profile status, wallet).
_SETTING = {
    "INTEREST_RECEIVED": "interests",
    "INTEREST_ACCEPTED": "interests",
    "INTEREST_DECLINED": "interests",
    "PROFILE_VIEWED": "profile_views",
    "NEW_MATCH": "new_matches",
}
SETTINGS = ("interests", "profile_views", "new_matches", "account")


def settings_of(db: Session, user_id: int) -> AlertSettings:
    """Someone's alert settings (an unsaved all-on default if they never changed any)."""
    row = db.get(AlertSettings, user_id)
    if row is None:
        row = AlertSettings(
            user_id=user_id, interests=True, profile_views=True, new_matches=True, account=True, categories=""
        )
    return row


def save_settings(db: Session, user_id: int, changes: dict) -> AlertSettings:
    row = db.get(AlertSettings, user_id)
    if row is None:
        row = settings_of(db, user_id)
        db.add(row)
    for key, value in changes.items():
        if key == "categories":
            value = ",".join(dict.fromkeys(c for c in value if c))  # no duplicates, keep order
        setattr(row, key, value)
    db.commit()
    return row


def notify(db: Session, user_id: int, kind: str, title: str, body: str) -> None:
    """Adds it to the person's notification list and, if their settings allow, pushes it to their phone."""
    db.add(Notification(user_id=user_id, kind=kind, title=title[:120], body=body[:500]))
    setting = getattr(AlertSettings, _SETTING.get(kind, "account"))
    row = db.execute(
        select(
            select(setting).where(AlertSettings.user_id == user_id).scalar_subquery(),
            select(func.array_agg(Device.fcm_token)).where(Device.user_id == user_id).scalar_subquery(),
        )
    ).one()
    wants, tokens = row[0] is not False, row[1] or []  # no settings row = everything on
    if wants:
        push.send(user_id, tokens, title, body)


def notify_new_match(db: Session, profile_id: int, gender: str, categories: list[str], title: str, body: str) -> int:
    """ "Get alerts": tells members who follow one of the new profile's categories (and want new-match
    alerts) about it. Only members looking for this gender. Returns how many were told."""
    if not categories:
        return 0

    follows = or_(*[func.concat(",", AlertSettings.categories, ",").contains(f",{c},") for c in categories])
    viewer_gender = "MALE" if gender == "FEMALE" else "FEMALE"
    member = (
        select(Membership.id)
        .where(
            Membership.user_id == AlertSettings.user_id, Membership.status == "ACTIVE", Membership.ends_at > utcnow()
        )
        .exists()
    )
    their_profile = (
        select(CustomerProfile.id)
        .where(CustomerProfile.user_id == AlertSettings.user_id, CustomerProfile.gender == viewer_gender)
        .exists()
    )
    user_ids = list(
        db.scalars(
            select(AlertSettings.user_id).where(
                AlertSettings.new_matches.is_(True),
                follows,
                member,
                their_profile,
                AlertSettings.user_id.not_in(
                    select(CustomerProfile.user_id)
                    .where(CustomerProfile.id == profile_id)
                    .where(CustomerProfile.user_id.is_not(None))
                ),
            )
        )
    )
    if not user_ids:
        return 0
    db.add_all(Notification(user_id=u, kind="NEW_MATCH", title=title[:120], body=body[:500]) for u in user_ids)
    tokens: dict[int, list[str]] = {}
    for uid, token in db.execute(select(Device.user_id, Device.fcm_token).where(Device.user_id.in_(user_ids))):
        tokens.setdefault(uid, []).append(token)
    for uid in user_ids:
        push.send(uid, tokens.get(uid, []), title, body)
    return len(user_ids)


def notify_admins(db: Session, kind: str, title: str, body: str) -> None:
    for admin_id in db.scalars(select(User.id).where(User.role == "ADMIN", User.status == "ACTIVE")):
        notify(db, admin_id, kind, title, body)


def register_device(db: Session, user_id: int, token: str, platform: str) -> None:
    device = db.scalar(select(Device).where(Device.fcm_token == token))
    if device is None:
        db.add(Device(user_id=user_id, fcm_token=token, platform=platform))
    else:
        device.user_id, device.platform = user_id, platform
    db.commit()


def forget_device(db: Session, user_id: int, token: str) -> None:
    device = db.scalar(select(Device).where(Device.fcm_token == token, Device.user_id == user_id))
    if device is not None:
        db.delete(device)
        db.commit()


def list_mine(db: Session, user_id: int, unread_only: bool, limit: int, offset: int) -> dict:
    """One page of notifications with the total and unread count, in a single query."""
    mine = Notification.user_id == user_id
    unread_count = (
        select(func.count()).where(mine, Notification.read_at.is_(None)).select_from(Notification).scalar_subquery()
    )
    query = select(Notification, func.count().over().label("total"), unread_count.label("unread")).where(mine)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    rows = db.execute(query.order_by(Notification.id.desc()).limit(limit).offset(offset)).all()
    if rows:
        return {"data": [r[0] for r in rows], "total": rows[0].total, "unread": rows[0].unread}
    # Empty page (none at all, or past the end): the counts still have to come from somewhere.
    counts = select(func.count(), unread_count).select_from(Notification).where(mine)
    if unread_only:
        counts = counts.where(Notification.read_at.is_(None))
    total, unread = db.execute(counts).one()
    return {"data": [], "total": total or 0, "unread": unread or 0}


def mark_read(db: Session, user_id: int, ids: list[int] | None) -> int:
    query = update(Notification).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    if ids:
        query = query.where(Notification.id.in_(ids))
    result = db.execute(query.values(read_at=utcnow()))
    db.commit()
    return result.rowcount
