"""/api/v1/me/devices and /api/v1/me/notifications: for every logged-in person (any role)."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_auth
from app.modules.common import CamelModel
from app.modules.notifications import service
from app.utils import Page, pagination

router = APIRouter(prefix="/me", tags=["Notifications"])


class DeviceIn(CamelModel):
    token: str = Field(min_length=10, max_length=255, description="The push token Firebase gives the app")
    platform: Literal["android", "ios"]

    model_config = {"json_schema_extra": {"example": {"token": "fcm-token-from-the-app-xxxxxxxx", "platform": "android"}}}


class ForgetDeviceIn(CamelModel):
    token: str = Field(min_length=10, max_length=255)


class NotificationOut(CamelModel):
    id: int
    kind: str          # e.g. PROFILE_APPROVED, CARD_CLAIMED, WALLET_TOPUP, LOW_DEPOSIT
    title: str
    body: str
    read_at: datetime | None
    created_at: datetime


class NotificationList(CamelModel):
    data: list[NotificationOut]
    page: int
    limit: int
    total: int
    unread: int        # for the badge on the bell icon


class ReadIn(CamelModel):
    ids: list[int] = Field(default_factory=list, description="Leave empty to mark everything as read")


class ReadOut(CamelModel):
    marked: int


@router.post("/devices", status_code=204, summary="Register this phone for push notifications (after login)")
def register(data: DeviceIn, me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    service.register_device(db, me.id, data.token, data.platform)
    return Response(status_code=204)


@router.post("/devices/forget", status_code=204, summary="Stop push notifications to this phone (on logout)")
def forget(data: ForgetDeviceIn, me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    service.forget_device(db, me.id, data.token)
    return Response(status_code=204)


@router.get("/notifications", response_model=NotificationList, summary="My notifications, newest first")
def my_notifications(unread_only: bool = Query(False, alias="unreadOnly"), page: Page = Depends(pagination),
                     me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    result = service.list_mine(db, me.id, unread_only, page.limit, page.offset)
    return {**result, "page": page.page, "limit": page.limit}


@router.post("/notifications/read", response_model=ReadOut, summary="Mark notifications as read (empty list = all)")
def read(data: ReadIn, me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    return {"marked": service.mark_read(db, me.id, data.ids)}
