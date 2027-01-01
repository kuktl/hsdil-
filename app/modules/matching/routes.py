from datetime import datetime, time
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_role
from app.modules.common import CamelModel
from app.modules.matching import service
from app.utils import Page, pagination

InterestStatus = Literal["PENDING", "ACCEPTED", "DECLINED"]
Category = Literal[
    "NRI", "NEW", "NEAR", "SOFTWARE", "GOVERNMENT", "BUSINESS", "SELF_EMPLOYED", "AGRICULTURE",
    "DIVORCEE", "SECOND_MARRIAGE", "HOROSCOPE", "VERIFIED", "RECENT",
]  # fmt: skip
LookingFor = Literal["BRIDE", "GROOM"]


class MatchCard(CamelModel):
    id: int
    profile_code: str
    name: str
    age: int | None
    height_cm: int | None
    profession: str | None
    city: str | None
    state: str | None
    country: str | None
    nri: bool
    job_sector: str | None
    caste: str | None
    mother_tongue: str | None
    marital_status: str | None
    verified: bool
    featured: bool = Field(description="A Platinum member's profile")
    is_new: bool
    joined_at: datetime | None
    last_active_at: datetime | None
    tags: list[Category] = Field(description="Categories this profile belongs to (the inbox groups by these)")
    match_percent: int
    gunas: float | None = Field(description="Horoscope match out of 36 (null when a birth star is missing)")
    preferences_met: int
    preferences_checked: int
    photo_url: str | None
    shortlisted: bool
    interest_sent: InterestStatus | None
    interest_received: InterestStatus | None


class MatchList(CamelModel):
    data: list[MatchCard]
    page: int
    limit: int
    total: int
    new_today: int = 0


class Contact(CamelModel):
    state: Literal["UNLOCKED", "CAN_UNLOCK", "LOCKED", "LIMIT_REACHED"]
    unlocked_by: Literal["INTEREST", "MEMBERSHIP"] | None
    plan_name: str | None
    used: int | None
    limit: int | None = Field(description="null = unlimited (or no membership)")
    phone: str | None
    person: str | None


class Preference(CamelModel):
    age_min: int | None
    age_max: int | None
    height_min_cm: int | None
    height_max_cm: int | None
    communities: str | None
    locations: str | None
    education: str | None
    marital_status: str | None
    notes: str | None


class ProfileView(MatchCard):
    full_name: str
    photos: list[str]
    about: str | None
    religion: str | None
    diet: str | None
    education: str | None
    education_field: str | None
    college: str | None
    employed_at: str | None
    annual_income: str | None
    father_occupation: str | None
    mother_occupation: str | None
    siblings: str | None
    native_place: str | None
    family_type: str | None
    family_values: str | None
    horoscope_hidden: bool
    rasi: str | None
    nakshatram: str | None
    gothram: str | None
    dosham: str | None
    time_of_birth: time | None
    birthplace: str | None
    horoscope_url: str | None = Field(description="The uploaded horoscope file, when there is one and it's visible")
    preference: Preference
    contact: Contact


class CategoryCount(CamelModel):
    code: Category
    count: int


class CategoryList(CamelModel):
    looking_for: LookingFor
    total: int
    data: list[CategoryCount]


class Viewer(CamelModel):
    profile: MatchCard
    times: int
    last_viewed_at: datetime


class ViewerList(CamelModel):
    data: list[Viewer]
    page: int
    limit: int
    total: int


class BlockedProfile(CamelModel):
    profile_id: int
    profile_code: str
    name: str
    photo_url: str | None
    reported: bool
    blocked_at: datetime


class BlockedList(CamelModel):
    data: list[BlockedProfile]


class InterestResult(CamelModel):
    status: InterestStatus
    message: str


class InterestContact(CamelModel):
    phone: str | None
    person: str | None


class InterestItem(CamelModel):
    id: int
    status: InterestStatus
    direction: Literal["RECEIVED", "SENT"]
    created_at: datetime
    responded_at: datetime | None
    profile: MatchCard
    contact: InterestContact | None


class InterestCounts(CamelModel):
    received: int
    sent: int
    accepted: int


class InterestList(CamelModel):
    data: list[InterestItem]
    page: int
    limit: int
    total: int
    counts: InterestCounts


class RespondIn(CamelModel):
    decision: Literal["ACCEPTED", "DECLINED"]


class ShortlistOut(CamelModel):
    shortlisted: bool


class BlockIn(CamelModel):
    reason: str | None = Field(None, max_length=300)
    report: bool = False


class BlockOut(CamelModel):
    blocked: bool


router = APIRouter(tags=["Customer: Matches"])
customer_only = require_role("CUSTOMER")


def _csv(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()]


@router.get("/matches", response_model=MatchList, summary="Matches for me, best first")
def matches(
    tab: Literal["all", "new", "nearby", "shortlisted"] = Query("all"),
    page: Page = Depends(pagination),
    me: CurrentUser = Depends(customer_only),
    db: Session = Depends(get_db),
):
    return {**service.matches(db, me.id, tab, page.limit, page.offset), "page": page.page, "limit": page.limit}


@router.get("/search", response_model=MatchList, summary="Search live profiles with filters")
def search(
    q: str | None = Query(None, max_length=60, description="Name, profile ID or profession"),
    age_min: int | None = Query(None, alias="ageMin", ge=18, le=80),
    age_max: int | None = Query(None, alias="ageMax", ge=18, le=80),
    communities: str | None = Query(None, description="Comma separated, e.g. Agarwal,Nair"),
    locations: str | None = Query(None, description="Comma separated cities, states or countries, e.g. Kerala,USA"),
    religions: str | None = Query(None, description="Comma separated, e.g. HINDU,JAIN"),
    mother_tongues: str | None = Query(None, alias="motherTongues", description="Comma separated, e.g. Hindi,Marathi"),
    education: str | None = Query(None, description="Comma separated: ENGINEERING, MEDICAL, MBA_CA, POST_GRADUATE"),
    marital_status: str | None = Query(None, alias="maritalStatus", description="Comma separated"),
    min_gunas: int | None = Query(
        None, alias="minGunas", ge=1, le=36, description="Only horoscopes matching this well"
    ),
    category: Category | None = Query(None, description="A home-screen category"),
    country: str | None = Query(None, max_length=60, description="e.g. USA, UK, Canada"),
    joined: Literal["today", "week", "month"] | None = Query(None, description="Joined within"),
    with_photo: bool = Query(False, alias="withPhoto"),
    sort: Literal["newest", "match", "views", "active"] = Query("newest"),
    looking_for: LookingFor | None = Query(
        None,
        alias="lookingFor",
        description="Ignored: customers always see the other side (grooms see brides, brides see grooms)",
        deprecated=True,
    ),
    page: Page = Depends(pagination),
    me: CurrentUser = Depends(customer_only),
    db: Session = Depends(get_db),
):
    filters = {
        "q": q,
        "age_min": age_min,
        "age_max": age_max,
        "communities": [c for c in _csv(communities) if c.lower() != "any"],
        "locations": _csv(locations),
        "religions": [r.upper() for r in _csv(religions)],
        "mother_tongues": _csv(mother_tongues),
        "education": _csv(education),
        "marital_status": _csv(marital_status),
        "min_gunas": min_gunas,
        "category": category,
        "country": country,
        "joined": joined,
        "with_photo": with_photo,
        "sort": sort,
    }
    return {**service.search(db, me.id, filters, page.limit, page.offset), "page": page.page, "limit": page.limit}


@router.get("/browse/categories", response_model=CategoryList, summary="Home categories with profile counts")
def categories(
    looking_for: LookingFor | None = Query(None, alias="lookingFor", description="Ignored", deprecated=True),
    me: CurrentUser = Depends(customer_only),
    db: Session = Depends(get_db),
):
    return service.categories(db, me.id)


@router.get("/me/profile-views", response_model=ViewerList, summary="Who viewed my profile")
def profile_views(
    page: Page = Depends(pagination), me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)
):
    return {**service.profile_views(db, me.id, page.limit, page.offset), "page": page.page, "limit": page.limit}


@router.get("/me/blocked", response_model=BlockedList, summary="Profiles I blocked")
def blocked(me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return {"data": service.blocked(db, me.id)}


@router.get(
    "/matches/{profile_id}",
    response_model=ProfileView,
    summary="A live profile (404 PROFILE_REMOVED when it's gone)",
)
def view(profile_id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.view(db, me.id, profile_id)


@router.post(
    "/matches/{profile_id}/contact",
    response_model=Contact,
    summary="Unlock the contact number (uses one contact from my plan)",
)
def unlock(profile_id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.unlock_contact(db, me.id, profile_id)


@router.post("/matches/{profile_id}/interest", response_model=InterestResult, summary="Send an interest")
def send_interest(profile_id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.send_interest(db, me.id, profile_id)


@router.put("/matches/{profile_id}/shortlist", response_model=ShortlistOut, summary="Add to my shortlist")
def add_shortlist(profile_id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.shortlist(db, me.id, profile_id, True)


@router.delete("/matches/{profile_id}/shortlist", response_model=ShortlistOut, summary="Remove from my shortlist")
def remove_shortlist(profile_id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.shortlist(db, me.id, profile_id, False)


@router.post("/matches/{profile_id}/block", response_model=BlockOut, summary="Block (and optionally report) a profile")
def block(profile_id: int, data: BlockIn, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.block(db, me.id, profile_id, data.reason, data.report)


@router.delete("/matches/{profile_id}/block", response_model=BlockOut, summary="Unblock a profile")
def unblock(profile_id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.unblock(db, me.id, profile_id)


@router.get("/interests", response_model=InterestList, summary="Interests I received, sent, or that were accepted")
def interests(
    box: Literal["received", "sent", "accepted"] = Query("received"),
    page: Page = Depends(pagination),
    me: CurrentUser = Depends(customer_only),
    db: Session = Depends(get_db),
):
    return {**service.interests(db, me.id, box, page.limit, page.offset), "page": page.page, "limit": page.limit}


@router.post("/interests/{id}/respond", response_model=InterestResult, summary="Accept or decline an interest")
def respond(id: int, data: RespondIn, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.respond(db, me.id, id, data.decision)
