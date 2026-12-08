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

# Categories that can be followed with "Get alerts" (the ones a new profile is tagged with).
Category = Literal[
    "NRI", "NEW", "SOFTWARE", "GOVERNMENT", "BUSINESS", "SELF_EMPLOYED", "AGRICULTURE", "DIVORCEE", "SECOND_MARRIAGE"
]


class DeviceIn(CamelModel):
    token: str = Field(min_length=10, max_length=255, description="The push token Firebase gives the app")
    platform: Literal["android", "ios"]

    model_config = {
        "json_schema_extra": {"example": {"token": "fcm-token-from-the-app-xxxxxxxx", "platform": "android"}}
    }


class ForgetDeviceIn(CamelModel):
    token: str = Field(min_length=10, max_length=255)


class NotificationOut(CamelModel):
    id: int
    kind: str
    title: str
    body: str
    read_at: datetime | None
    created_at: datetime


class NotificationList(CamelModel):
    data: list[NotificationOut]
    page: int
    limit: int
    total: int
    unread: int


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
def my_notifications(
    unread_only: bool = Query(False, alias="unreadOnly"),
    page: Page = Depends(pagination),
    me: CurrentUser = Depends(require_auth),
    db: Session = Depends(get_db),
):
    result = service.list_mine(db, me.id, unread_only, page.limit, page.offset)
    return {**result, "page": page.page, "limit": page.limit}


@router.post("/notifications/read", response_model=ReadOut, summary="Mark notifications as read (empty list = all)")
def read(data: ReadIn, me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    return {"marked": service.mark_read(db, me.id, data.ids)}


class AlertSettingsOut(CamelModel):
    interests: bool = Field(description="Interests received, accepted or declined")
    profile_views: bool = Field(description="Someone viewed my profile")
    new_matches: bool = Field(description="New profiles in the categories I follow")
    account: bool = Field(description="Plan, payments and profile review")
    categories: list[str] = Field(description='Home-screen categories followed with "Get alerts"')


class AlertSettingsIn(CamelModel):
    interests: bool | None = None
    profile_views: bool | None = None
    new_matches: bool | None = None
    account: bool | None = None
    categories: list[Category] | None = Field(None, max_length=20)


def _settings_out(row) -> dict:
    return {
        **{k: getattr(row, k) for k in service.SETTINGS},
        "categories": [c for c in row.categories.split(",") if c],
    }


@router.get("/alerts", response_model=AlertSettingsOut, summary="My notification settings")
def get_alerts(me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    return _settings_out(service.settings_of(db, me.id))


@router.patch(
    "/alerts",
    response_model=AlertSettingsOut,
    summary='Change my notification settings or "Get alerts" categories (only the fields sent change)',
)
def update_alerts(data: AlertSettingsIn, me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    changes = data.model_dump(exclude_none=True)
    return _settings_out(service.save_settings(db, me.id, changes))
