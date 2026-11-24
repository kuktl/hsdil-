"""In-app notifications with push delivery.

notify() and notify_admins() don't commit, so a notification is saved atomically with the
action that caused it.
"""

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.integrations import push
from app.models import Device, Notification, User, utcnow


def notify(db: Session, user_id: int, kind: str, title: str, body: str) -> None:
    db.add(Notification(user_id=user_id, kind=kind, title=title[:120], body=body[:500]))
    tokens = list(db.scalars(select(Device.fcm_token).where(Device.user_id == user_id)))
    push.send(user_id, tokens, title, body)


def notify_admins(db: Session, kind: str, title: str, body: str) -> None:
    for admin_id in db.scalars(select(User.id).where(User.role == "ADMIN", User.status == "ACTIVE")):
        notify(db, admin_id, kind, title, body)


def register_device(db: Session, user_id: int, token: str, platform: str) -> None:
    """Register a push token, reassigning it if another user registered it before."""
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
    query = select(Notification).where(Notification.user_id == user_id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    rows = db.scalars(query.order_by(Notification.id.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    unread = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )
    return {"data": list(rows), "total": total, "unread": unread}


def mark_read(db: Session, user_id: int, ids: list[int] | None) -> int:
    """Mark the given notifications (all when ids is empty) as read; returns the count."""
    query = update(Notification).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    if ids:
        query = query.where(Notification.id.in_(ids))
    result = db.execute(query.values(read_at=utcnow()))
    db.commit()
    return result.rowcount
