"""Leads from the landing website (haldi-matrimony.vercel.app) before the app launches.

The website's js/config.js points FORM_ENDPOINT here (POST /api/v1/leads). It sends:
  {"type": "app_notify",      "phone": "+919876543210", "page": …, "at": …}
  {"type": "callback",        "name": …, "phone": …, "for": "Daughter", "time": "Evening (4–8)", …}
  {"type": "verified_signup", "phone": …, "intent": …}     (after OTP on the website)
The website only checks that the answer is OK, so this answers {"ok": true}.
Admin works through them: NEW -> CONTACTED -> CLOSED.
"""

from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_role
from app.errors import not_found
from app.logger import log, mask_phone
from app.models import Lead, utcnow
from app.modules.auth.routes import auth_rate_limit
from app.modules.common import CamelModel, Phone
from app.modules.notifications.service import notify_admins
from app.utils import Page, pagination

LeadType = Literal["app_notify", "callback", "verified_signup"]
LeadStatus = Literal["NEW", "CONTACTED", "CLOSED"]


class LeadIn(CamelModel):
    type: LeadType
    phone: Phone
    name: str | None = Field(None, max_length=100)
    looking_for: str | None = Field(None, max_length=30)
    best_time: str | None = Field(None, max_length=50)
    intent: str | None = Field(None, max_length=50)
    page: str | None = Field(None, max_length=300)

    @model_validator(mode="before")
    @classmethod
    def _website_names(cls, data):
        """The website calls them "for" and "time"."""
        if isinstance(data, dict):
            data = dict(data)
            if "for" in data and "lookingFor" not in data:
                data["lookingFor"] = data.pop("for")
            if "time" in data and "bestTime" not in data:
                data["bestTime"] = data.pop("time")
        return data

    model_config = {"json_schema_extra": {"example": {
        "type": "callback", "name": "Lakshmi", "phone": "+919876543210", "for": "Daughter", "time": "Evening (4–8)"}}}


class LeadOk(CamelModel):
    ok: bool


class LeadOut(CamelModel):
    id: int
    type: str
    phone: str
    name: str | None
    looking_for: str | None
    best_time: str | None
    intent: str | None
    page: str | None
    status: str
    note: str | None
    created_at: datetime
    updated_at: datetime


class LeadList(CamelModel):
    data: list[LeadOut]
    page: int
    limit: int
    total: int


class LeadUpdateIn(CamelModel):
    status: LeadStatus | None = None
    note: str | None = Field(None, max_length=500)


# ============================================================== Public (the website)
router = APIRouter(tags=["Website leads"])


@router.post("/leads", response_model=LeadOk, dependencies=[Depends(auth_rate_limit)],
             summary="The landing website's forms: notify me, request a call, verified sign-up")
def create_lead(data: LeadIn, db: Session = Depends(get_db)):
    # The same number pressing the same button again within a day updates the earlier lead.
    earlier = db.scalar(select(Lead).where(Lead.phone == data.phone, Lead.type == data.type,
                                           Lead.created_at > utcnow() - timedelta(days=1)))
    values = data.model_dump(exclude_unset=True)
    if earlier is not None:
        for k, v in values.items():
            setattr(earlier, k, v)
        log.info("LEADS", f"Website lead repeated ({data.type}, {mask_phone(data.phone)}): updated lead #{earlier.id}")
    else:
        lead = Lead(**values, status="NEW")
        db.add(lead)
        db.flush()
        if data.type == "callback":
            notify_admins(db, "LEAD_CALLBACK", "Call-back requested",
                          f"{data.name or 'Someone'} ({data.phone}) asked for a call"
                          + (f", {data.best_time}" if data.best_time else ""))
        log.success("LEADS", f"New website lead #{lead.id}: {data.type} from {mask_phone(data.phone)}")
    db.commit()
    return {"ok": True}


# ============================================================== Admin
admin_router = APIRouter(prefix="/admin/leads", tags=["Admin: Website leads"])
admin_only = require_role("ADMIN")


@admin_router.get("", response_model=LeadList, summary="Website leads, newest first")
def list_leads(type: LeadType | None = Query(None), status: LeadStatus | None = Query(None),
               q: str | None = Query(None, max_length=100, description="Name or phone"),
               page: Page = Depends(pagination), _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    query = select(Lead)
    if type:
        query = query.where(Lead.type == type)
    if status:
        query = query.where(Lead.status == status)
    if q and q.strip():
        query = query.where(or_(Lead.name.ilike(f"%{q.strip()}%"), Lead.phone.ilike(f"%{q.strip()}%")))
    rows = db.scalars(query.order_by(Lead.id.desc()).limit(page.limit).offset(page.offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return {"data": rows, "page": page.page, "limit": page.limit, "total": total}


@admin_router.patch("/{id}", response_model=LeadOut, summary="Mark a lead contacted or closed, add a note")
def update_lead(id: int, data: LeadUpdateIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    lead = db.get(Lead, id)
    if lead is None:
        raise not_found("Lead not found")
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(lead, k, v)
    db.commit()
    log.info("LEADS", f"Admin #{admin.id} updated lead #{id}: {lead.status}")
    return lead
