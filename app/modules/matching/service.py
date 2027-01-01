from datetime import date, timedelta

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.errors import AppError, bad_request, conflict, not_found
from app.logger import log
from app.models import (
    ContactView,
    CustomerProfile,
    Interest,
    Membership,
    MembershipPlan,
    ProfileBlock,
    ProfilePhoto,
    ProfileView,
    Shortlist,
    User,
    utcnow,
)
from app.modules.matching import horoscope
from app.modules.membership.service import active_membership, usage
from app.modules.notifications.service import notify, notify_admins

CANDIDATE_POOL = 300
NEW_DAYS = 7
JOINED_DAYS = {"today": 1, "week": 7, "month": 30}
RECENT_DAYS = 7
GOOD_GUNAS = 18  # the usual minimum for a horoscope match
SECOND_MARRIAGE = ("DIVORCED", "WIDOWED", "AWAITING_DIVORCE")
SECTOR_CATEGORIES = ("SOFTWARE", "GOVERNMENT", "BUSINESS", "SELF_EMPLOYED", "AGRICULTURE")
# The categories on the members' home screen, in the order the app shows them.
CATEGORIES = (
    "NRI", "NEW", "NEAR", *SECTOR_CATEGORIES, "DIVORCEE", "SECOND_MARRIAGE", "HOROSCOPE", "VERIFIED", "RECENT",
)  # fmt: skip
INDIA = ("india", "in", "bharat", "")
EDUCATION_LABELS = {
    "ENGINEERING": "Engineering",
    "MEDICAL": "Medical",
    "MBA_CA": "MBA / CA",
    "POST_GRADUATE": "Post-graduate",
    "GRADUATE": "Graduate",
    "OTHER": "Other",
}


def membership_required(msg: str) -> AppError:
    return AppError(403, "MEMBERSHIP_REQUIRED", msg)


def _csv(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip() and x.strip().lower() != "any"]


def age_of(dob: date | None, today: date | None = None) -> int | None:
    if dob is None:
        return None
    today = today or date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _dob_bounds(age_min: int | None, age_max: int | None) -> tuple[date | None, date | None]:
    today = date.today()
    latest = today.replace(year=today.year - age_min) if age_min else None
    earliest = today.replace(year=today.year - age_max - 1) + timedelta(days=1) if age_max else None
    return earliest, latest


def _lower(v: str | None) -> str:
    return (v or "").strip().lower()


def _where(p: CustomerProfile) -> str:
    """City, state and country in one string, for location matching."""
    return ", ".join(x for x in (p.city, p.state, p.country) if x)


def _place_matches(city: str | None, wanted: list[str]) -> bool:
    if not city:
        return False
    c = city.lower()
    for w in wanted:
        tokens = [t.strip().lower() for t in w.replace("/", ",").split(",") if t.strip()]
        if any(t in c for t in tokens):
            return True
    return False


def _community_matches(caste: str | None, wanted: list[str]) -> bool:
    return bool(caste) and any(w.lower() in caste.lower() for w in wanted)


def score(viewer: CustomerProfile, other: CustomerProfile) -> tuple[int, int, int]:
    """(percent, preferences met, preferences checked) of how well `other` fits `viewer`, both ways."""
    checks: list[bool] = []
    other_age, viewer_age = age_of(other.date_of_birth), age_of(viewer.date_of_birth)
    if (viewer.pref_age_min or viewer.pref_age_max) and other_age is not None:
        checks.append((viewer.pref_age_min or 0) <= other_age <= (viewer.pref_age_max or 200))
    if (viewer.pref_height_min_cm or viewer.pref_height_max_cm) and other.height_cm:
        checks.append((viewer.pref_height_min_cm or 0) <= other.height_cm <= (viewer.pref_height_max_cm or 999))
    if _csv(viewer.pref_communities):
        checks.append(_community_matches(other.caste, _csv(viewer.pref_communities)))
    if _csv(viewer.pref_locations):
        checks.append(_place_matches(_where(other), _csv(viewer.pref_locations)))
    if _csv(viewer.pref_education):
        checks.append(other.education_field in _csv(viewer.pref_education))
    if _csv(viewer.pref_marital_status):
        checks.append(other.marital_status in _csv(viewer.pref_marital_status))
    if _csv(viewer.pref_religions):
        checks.append(other.religion in _csv(viewer.pref_religions))
    elif viewer.religion and other.religion:
        checks.append(viewer.religion == other.religion)
    if _csv(viewer.pref_mother_tongues):
        checks.append(_lower(other.mother_tongue) in {_lower(t) for t in _csv(viewer.pref_mother_tongues)})
    elif viewer.mother_tongue and other.mother_tongue:
        checks.append(_lower(viewer.mother_tongue) == _lower(other.mother_tongue))
    if (other.pref_age_min or other.pref_age_max) and viewer_age is not None:
        checks.append((other.pref_age_min or 0) <= viewer_age <= (other.pref_age_max or 200))
    if _csv(other.pref_communities):
        checks.append(_community_matches(viewer.caste, _csv(other.pref_communities)))
    met, total = sum(checks), len(checks)
    if total == 0:
        return 70, 0, 0
    return max(40, round(100 * met / total)), met, total


def _my_profile(db: Session, user_id: int) -> CustomerProfile:
    """The caller's own profile. Haldi is members-only: nothing is visible without an active plan."""
    # One round trip for the profile and the membership check (the database is far away).
    is_member = (
        select(Membership.id)
        .where(Membership.user_id == user_id, Membership.status == "ACTIVE", Membership.ends_at > utcnow())
        .exists()
    )
    row = db.execute(select(CustomerProfile, is_member).where(CustomerProfile.user_id == user_id)).first()
    p = row[0] if row else None
    if p is None or not p.gender:
        raise AppError(409, "PROFILE_INCOMPLETE", "Add your basic details (including gender) to see matches")
    if not row[1]:
        raise membership_required("Choose a plan to see profiles. Haldi is for members only.")
    return p


def _wanted_gender(viewer: CustomerProfile) -> str:
    """Customers only ever see the other side: grooms see brides, brides see grooms."""
    return "FEMALE" if viewer.gender == "MALE" else "MALE"


def _nri():
    return and_(CustomerProfile.country.is_not(None), func.lower(func.trim(CustomerProfile.country)).not_in(INDIA))


def is_nri(country: str | None) -> bool:
    return bool(country) and country.strip().lower() not in INDIA


def _has_photo():
    return exists().where(ProfilePhoto.profile_id == CustomerProfile.id)


def _active_since(days: int):
    return exists().where(User.id == CustomerProfile.user_id, User.last_active_at >= utcnow() - timedelta(days=days))


def _category(viewer: CustomerProfile, category: str):
    """SQL condition for a home-screen category (HOROSCOPE is filtered by score instead)."""
    if category == "NRI":
        return _nri()
    if category == "NEW":
        return CustomerProfile.approved_at >= utcnow() - timedelta(days=JOINED_DAYS["month"])
    if category == "NEAR":
        town = (viewer.city or "").split(",")[0].strip()
        return CustomerProfile.city.ilike(f"%{town}%") if town else CustomerProfile.id.is_(None)
    if category in SECTOR_CATEGORIES:
        return CustomerProfile.job_sector == category
    if category == "DIVORCEE":
        return CustomerProfile.marital_status == "DIVORCED"
    if category == "SECOND_MARRIAGE":
        return CustomerProfile.marital_status.in_(SECOND_MARRIAGE)
    if category == "VERIFIED":
        return _has_photo()
    if category == "RECENT":
        return _active_since(RECENT_DAYS)
    return None


def tags(p: CustomerProfile) -> list[str]:
    """The categories a profile belongs to (the inbox groups by these)."""
    out = []
    if is_nri(p.country):
        out.append("NRI")
    if p.approved_at and p.approved_at >= utcnow() - timedelta(days=JOINED_DAYS["month"]):
        out.append("NEW")
    if p.job_sector in SECTOR_CATEGORIES:
        out.append(p.job_sector)
    if p.marital_status == "DIVORCED":
        out.append("DIVORCEE")
    if p.marital_status in SECOND_MARRIAGE:
        out.append("SECOND_MARRIAGE")
    return out


def _visible(viewer: CustomerProfile, user_id: int):
    blocked = exists().where(ProfileBlock.user_id == user_id, ProfileBlock.profile_id == CustomerProfile.id)
    return and_(
        CustomerProfile.status == "APPROVED",
        CustomerProfile.id != viewer.id,
        CustomerProfile.gender == _wanted_gender(viewer),
        ~blocked,
        or_(
            CustomerProfile.user_id.is_(None),
            exists().where(User.id == CustomerProfile.user_id, User.status == "ACTIVE"),
        ),
    )


def _first_photos(db: Session, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    rows = db.execute(
        select(ProfilePhoto.profile_id, ProfilePhoto.id)
        .where(ProfilePhoto.profile_id.in_(ids))
        .order_by(ProfilePhoto.profile_id, ProfilePhoto.position)
    ).all()
    out: dict[int, int] = {}
    for pid, photo_id in rows:
        out.setdefault(pid, photo_id)
    return out


def _photo_url(profile_id: int, photo_id: int | None) -> str | None:
    return f"/api/v1/profiles/{profile_id}/photos/{photo_id}" if photo_id else None


def _short(p: CustomerProfile) -> str:
    return f"{p.name} {p.surname[0]}." if p.surname else p.name


def _full(p: CustomerProfile) -> str:
    return f"{p.name} {p.surname}" if p.surname else p.name


def _card_extras(db: Session, viewer: CustomerProfile, user_id: int, ids: list[int]) -> dict[int, tuple]:
    """Everything a card needs besides the profile row, for many profiles in ONE query:
    first photo, shortlisted, interest sent / received, owner's last activity, featured."""
    if not ids:
        return {}
    p = CustomerProfile
    first_photo = (
        select(ProfilePhoto.id)
        .where(ProfilePhoto.profile_id == p.id)
        .order_by(ProfilePhoto.position, ProfilePhoto.id)
        .limit(1)
        .scalar_subquery()
    )
    shortlisted = (
        select(Shortlist.profile_id).where(Shortlist.user_id == user_id, Shortlist.profile_id == p.id).exists()
    )
    sent = (
        select(Interest.status)
        .where(Interest.from_user_id == user_id, Interest.to_profile_id == p.id)
        .limit(1)
        .scalar_subquery()
    )
    received = (
        select(Interest.status)
        .where(Interest.to_profile_id == viewer.id, Interest.from_user_id == p.user_id)
        .limit(1)
        .scalar_subquery()
    )
    last_active = select(User.last_active_at).where(User.id == p.user_id).scalar_subquery()
    # Platinum members' profiles are shown as Featured.
    featured = (
        select(Membership.id)
        .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
        .where(
            Membership.user_id == p.user_id,
            Membership.status == "ACTIVE",
            Membership.ends_at > utcnow(),
            MembershipPlan.code == "PLATINUM",
        )
        .exists()
    )
    rows = db.execute(
        select(p.id, first_photo, shortlisted, sent, received, last_active, featured).where(p.id.in_(ids))
    ).all()
    return {r[0]: tuple(r[1:]) for r in rows}


def _cards(db: Session, viewer: CustomerProfile, user_id: int, profiles: list[CustomerProfile]) -> list:
    extras = _card_extras(db, viewer, user_id, [p.id for p in profiles])
    new_since = utcnow() - timedelta(days=NEW_DAYS)
    cards = []
    for p in profiles:
        photo_id, is_shortlisted, sent, received, last_active, is_featured = extras.get(
            p.id, (None, False, None, None, None, False)
        )
        pct, met, total = score(viewer, p)
        cards.append(
            {
                "id": p.id,
                "profile_code": p.profile_code,
                "name": _short(p),
                "age": age_of(p.date_of_birth),
                "height_cm": p.height_cm,
                "profession": p.profession,
                "city": p.city,
                "state": p.state,
                "country": p.country,
                "nri": is_nri(p.country),
                "job_sector": p.job_sector,
                "caste": p.caste,
                "mother_tongue": p.mother_tongue,
                "marital_status": p.marital_status,
                "verified": True,
                "featured": bool(is_featured),
                "is_new": bool(p.approved_at and p.approved_at >= new_since),
                "joined_at": p.approved_at,
                "last_active_at": last_active,
                "tags": tags(p),
                "match_percent": pct,
                "gunas": horoscope.for_pair(viewer, p),
                "preferences_met": met,
                "preferences_checked": total,
                "photo_url": _photo_url(p.id, photo_id),
                "shortlisted": bool(is_shortlisted),
                "interest_sent": sent,
                "interest_received": received,
            }
        )
    return cards


def matches(db: Session, user_id: int, tab: str, limit: int, offset: int) -> dict:
    viewer = _my_profile(db, user_id)  # also checks the membership
    query = select(CustomerProfile).where(_visible(viewer, user_id))
    if tab == "new":
        query = query.where(CustomerProfile.approved_at >= utcnow() - timedelta(days=NEW_DAYS))
    elif tab == "nearby":
        if not viewer.city:
            raise AppError(409, "PROFILE_INCOMPLETE", "Add the city you live in to see families nearby")
        query = query.where(CustomerProfile.city.ilike(f"%{viewer.city.split(',')[0].strip()}%"))
    elif tab == "shortlisted":
        query = query.join(Shortlist, Shortlist.profile_id == CustomerProfile.id).where(Shortlist.user_id == user_id)
    pool = list(db.scalars(query.order_by(CustomerProfile.approved_at.desc().nullslast()).limit(CANDIDATE_POOL)))
    if tab == "all":
        pool.sort(key=lambda p: score(viewer, p)[0], reverse=True)
    page = pool[offset : offset + limit]
    day_ago = utcnow() - timedelta(days=1)
    # The pool is newest-first, so when it isn't cut off before reaching a day ago it already
    # holds every profile approved in the last day: count those instead of asking the database.
    oldest = min((p.approved_at for p in pool if p.approved_at), default=None)
    pool_has_whole_day = len(pool) < CANDIDATE_POOL or (oldest is not None and oldest < day_ago)
    if tab in ("all", "new") and pool_has_whole_day:
        new_today = sum(1 for p in pool if p.approved_at and p.approved_at >= day_ago)
    else:
        new_today = (
            db.scalar(
                select(func.count())
                .select_from(CustomerProfile)
                .where(_visible(viewer, user_id), CustomerProfile.approved_at >= day_ago)
            )
            or 0
        )
    return {"data": _cards(db, viewer, user_id, page), "total": len(pool), "new_today": new_today}


def _filtered(db: Session, viewer: CustomerProfile, user_id: int, f: dict):
    query = select(CustomerProfile).where(_visible(viewer, user_id))
    if f.get("q"):
        like = f"%{f['q'].strip()}%"
        query = query.where(
            or_(
                CustomerProfile.name.ilike(like),
                CustomerProfile.surname.ilike(like),
                CustomerProfile.profile_code.ilike(like),
                CustomerProfile.profession.ilike(like),
            )
        )
    earliest, latest = _dob_bounds(f.get("age_min"), f.get("age_max"))
    if latest:
        query = query.where(CustomerProfile.date_of_birth <= latest)
    if earliest:
        query = query.where(CustomerProfile.date_of_birth >= earliest)
    if f.get("communities"):
        query = query.where(or_(*[CustomerProfile.caste.ilike(f"%{c}%") for c in f["communities"]]))
    if f.get("locations"):
        tokens = [t.strip() for loc in f["locations"] for t in loc.replace("/", ",").split(",") if t.strip()]
        query = query.where(
            or_(
                *[
                    or_(
                        CustomerProfile.city.ilike(f"%{t}%"),
                        CustomerProfile.state.ilike(f"%{t}%"),
                        CustomerProfile.country.ilike(f"%{t}%"),
                    )
                    for t in tokens
                ]
            )
        )
    if f.get("religions"):
        query = query.where(CustomerProfile.religion.in_(f["religions"]))
    if f.get("mother_tongues"):
        tongues = [_lower(t) for t in f["mother_tongues"]]
        query = query.where(func.lower(func.trim(CustomerProfile.mother_tongue)).in_(tongues))
    if f.get("education"):
        query = query.where(CustomerProfile.education_field.in_(f["education"]))
    if f.get("marital_status"):
        query = query.where(CustomerProfile.marital_status.in_(f["marital_status"]))
    if f.get("category") and (cond := _category(viewer, f["category"])) is not None:
        query = query.where(cond)
    if f.get("country"):
        query = query.where(CustomerProfile.country.ilike(f"%{f['country'].strip()}%"))
    if f.get("joined"):
        query = query.where(CustomerProfile.approved_at >= utcnow() - timedelta(days=JOINED_DAYS[f["joined"]]))
    if f.get("with_photo"):
        query = query.where(_has_photo())
    return query


def _views_count():
    return (
        select(func.coalesce(func.sum(ProfileView.times), 0))
        .where(ProfileView.profile_id == CustomerProfile.id)
        .scalar_subquery()
    )


def search(db: Session, user_id: int, f: dict, limit: int, offset: int) -> dict:
    viewer = _my_profile(db, user_id)
    query = _filtered(db, viewer, user_id, f)
    sort = f.get("sort") or "newest"
    if sort == "views":
        ordered = query.order_by(_views_count().desc(), CustomerProfile.approved_at.desc().nullslast())
    elif sort == "active":
        last = select(User.last_active_at).where(User.id == CustomerProfile.user_id).scalar_subquery()
        ordered = query.order_by(last.desc().nullslast(), CustomerProfile.approved_at.desc().nullslast())
    else:
        ordered = query.order_by(CustomerProfile.approved_at.desc().nullslast(), CustomerProfile.id.desc())
    min_gunas = f.get("min_gunas") or (GOOD_GUNAS if f.get("category") == "HOROSCOPE" else None)
    if min_gunas or sort == "match":
        pool = list(db.scalars(ordered.limit(CANDIDATE_POOL)))
        if min_gunas:
            pool = [p for p in pool if (horoscope.for_pair(viewer, p) or 0) >= min_gunas]
        if sort == "match":
            pool.sort(key=lambda p: score(viewer, p)[0], reverse=True)
        return {"data": _cards(db, viewer, user_id, pool[offset : offset + limit]), "total": len(pool)}
    rows, total = _page_with_total(db, ordered, limit, offset)
    return {"data": _cards(db, viewer, user_id, [r[0] for r in rows]), "total": total}


def _page_with_total(db: Session, query, limit: int, offset: int) -> tuple[list, int]:
    """One page of rows plus the total, in one round trip (count(*) OVER () rides along)."""
    rows = db.execute(query.add_columns(func.count().over()).limit(limit).offset(offset)).all()
    if rows:
        return rows, rows[0][-1]
    if offset == 0:
        return [], 0
    return [], db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0


def categories(db: Session, user_id: int) -> dict:
    """How many profiles each home-screen category has right now."""
    viewer = _my_profile(db, user_id)
    visible = _visible(viewer, user_id)
    # Every category's count in one query (count ... FILTER (WHERE ...)), not one query each.
    sql_cats = [c for c in CATEGORIES if c != "HOROSCOPE"]
    row = db.execute(
        select(func.count(), *[func.count().filter(_category(viewer, c)) for c in sql_cats])
        .select_from(CustomerProfile)
        .where(visible)
    ).one()
    total = row[0] or 0
    counts = dict(zip(sql_cats, row[1:], strict=True))
    if "HOROSCOPE" in CATEGORIES:  # needs each pair's guna score, worked out in Python
        pool = db.scalars(select(CustomerProfile).where(visible).limit(CANDIDATE_POOL))
        counts["HOROSCOPE"] = sum(1 for p in pool if (horoscope.for_pair(viewer, p) or 0) >= GOOD_GUNAS)
    return {
        "looking_for": "BRIDE" if _wanted_gender(viewer) == "FEMALE" else "GROOM",
        "total": total,
        "data": [{"code": c, "count": counts[c] or 0} for c in CATEGORIES],
    }


def _record_view(db: Session, user_id: int, viewer: CustomerProfile, p: CustomerProfile) -> None:
    now = utcnow()
    stmt = insert(ProfileView).values(viewer_user_id=user_id, profile_id=p.id, times=1, first_viewed_at=now,
                                      last_viewed_at=now)  # fmt: skip
    stmt = stmt.on_conflict_do_update(
        index_elements=["viewer_user_id", "profile_id"],
        set_={"times": ProfileView.times + 1, "last_viewed_at": now},
    ).returning(ProfileView.times)
    times = db.scalar(stmt)
    if times == 1 and p.user_id:
        notify(db, p.user_id, "PROFILE_VIEWED", f"{_short(viewer)} viewed your profile", "Send an interest to connect.")
    db.commit()


def profile_views(db: Session, user_id: int, limit: int, offset: int) -> dict:
    """Who opened my profile, latest first (only live profiles)."""
    viewer = _my_profile(db, user_id)
    base = (
        select(CustomerProfile, ProfileView.times, ProfileView.last_viewed_at)
        .join(ProfileView, ProfileView.viewer_user_id == CustomerProfile.user_id)
        .where(ProfileView.profile_id == viewer.id, _visible(viewer, user_id))
    )
    rows, total = _page_with_total(db, base.order_by(ProfileView.last_viewed_at.desc()), limit, offset)
    cards = {c["id"]: c for c in _cards(db, viewer, user_id, [r[0] for r in rows])}
    return {
        "data": [{"profile": cards[p.id], "times": t, "last_viewed_at": at} for p, t, at, _ in rows],
        "total": total,
    }


def blocked(db: Session, user_id: int) -> list[dict]:
    rows = db.execute(
        select(CustomerProfile, ProfileBlock.reported, ProfileBlock.created_at)
        .join(ProfileBlock, ProfileBlock.profile_id == CustomerProfile.id)
        .where(ProfileBlock.user_id == user_id)
        .order_by(ProfileBlock.created_at.desc())
    ).all()
    photos = _first_photos(db, [p.id for p, _, _ in rows])
    return [
        {
            "profile_id": p.id,
            "profile_code": p.profile_code,
            "name": _short(p),
            "photo_url": _photo_url(p.id, photos.get(p.id)),
            "reported": reported,
            "blocked_at": at,
        }
        for p, reported, at in rows
    ]


def unblock(db: Session, user_id: int, profile_id: int) -> dict:
    row = db.get(ProfileBlock, (user_id, profile_id))
    if row is not None:
        db.delete(row)
        db.commit()
    return {"blocked": False}


def _target(db: Session, user_id: int, viewer: CustomerProfile, profile_id: int) -> CustomerProfile:
    p = db.get(CustomerProfile, profile_id)
    owner = db.get(User, p.user_id) if p and p.user_id else None
    blocked = db.get(ProfileBlock, (user_id, profile_id)) is not None
    other_side = p is not None and p.gender == _wanted_gender(viewer)
    if p is None or p.status != "APPROVED" or (owner and owner.status != "ACTIVE") or blocked or not other_side:
        raise AppError(404, "PROFILE_REMOVED", "This profile is no longer available")
    return p


def _accepted_between(db: Session, user_id: int, my_profile_id: int, other: CustomerProfile) -> bool:
    conds = [and_(Interest.from_user_id == user_id, Interest.to_profile_id == other.id)]
    if other.user_id:
        conds.append(and_(Interest.from_user_id == other.user_id, Interest.to_profile_id == my_profile_id))
    return bool(db.scalar(select(exists().where(or_(*conds), Interest.status == "ACCEPTED"))))


def _contact(db: Session, user_id: int, viewer: CustomerProfile, p: CustomerProfile) -> dict:
    current = active_membership(db, user_id)
    used = limit = None
    plan_name = None
    if current is not None:
        m, plan = current
        used, limit, plan_name = usage(db, m)["contacts_used"], plan.contact_limit, plan.name
    viewed = db.get(ContactView, (user_id, p.id)) is not None
    via_interest = _accepted_between(db, user_id, viewer.id, p)
    if viewed or via_interest:
        state = "UNLOCKED"
    elif current is None:
        state = "LOCKED"
    elif limit is not None and used >= limit:
        state = "LIMIT_REACHED"
    else:
        state = "CAN_UNLOCK"
    unlocked = state == "UNLOCKED"
    return {
        "state": state,
        "unlocked_by": ("INTEREST" if via_interest else "MEMBERSHIP") if unlocked else None,
        "plan_name": plan_name,
        "used": used,
        "limit": limit,
        "phone": p.contact_phone if unlocked else None,
        "person": p.contact_person if unlocked else None,
    }


def view(db: Session, user_id: int, profile_id: int) -> dict:
    viewer = _my_profile(db, user_id)
    p = _target(db, user_id, viewer, profile_id)
    _record_view(db, user_id, viewer, p)
    accepted = _accepted_between(db, user_id, viewer.id, p)
    card = _cards(db, viewer, user_id, [p])[0]
    photos = db.scalars(
        select(ProfilePhoto.id).where(ProfilePhoto.profile_id == p.id).order_by(ProfilePhoto.position)
    ).all()
    owner = db.get(User, p.user_id) if p.user_id else None
    horoscope_hidden = p.horoscope_private and not accepted
    return {
        **card,
        "full_name": _full(p),
        "photos": [_photo_url(p.id, ph) for ph in photos],
        "last_active_at": owner.last_active_at if owner else None,
        "about": p.about,
        "religion": p.religion,
        "marital_status": p.marital_status,
        "diet": p.diet,
        "education": p.qualification,
        "education_field": p.education_field,
        "college": p.college,
        "employed_at": p.employed_at,
        "annual_income": p.annual_income,
        "father_occupation": p.father_occupation,
        "mother_occupation": p.mother_occupation,
        "siblings": p.siblings_details,
        "native_place": p.native_place,
        "family_type": p.family_type,
        "family_values": p.family_values,
        "horoscope_hidden": horoscope_hidden,
        "rasi": None if horoscope_hidden else p.rasi,
        "nakshatram": None if horoscope_hidden else p.nakshatram,
        "gothram": None if horoscope_hidden else p.gothram,
        "dosham": None if horoscope_hidden else p.dosham,
        "time_of_birth": None if horoscope_hidden else p.time_of_birth,
        "birthplace": None if horoscope_hidden else p.birthplace,
        "horoscope_url": None if horoscope_hidden or not p.horoscope_key else f"/api/v1/profiles/{p.id}/horoscope",
        "preference": {
            "age_min": p.pref_age_min,
            "age_max": p.pref_age_max,
            "height_min_cm": p.pref_height_min_cm,
            "height_max_cm": p.pref_height_max_cm,
            "communities": p.pref_communities,
            "locations": p.pref_locations,
            "education": ", ".join(EDUCATION_LABELS.get(e, e) for e in _csv(p.pref_education)) or None,
            "marital_status": p.pref_marital_status,
            "notes": p.preference_1,
        },
        "contact": _contact(db, user_id, viewer, p),
    }


def horoscope_visible(db: Session, viewer_id: int, viewer_role: str, p: CustomerProfile) -> bool:
    """Admins and the owner always; members of the other side when the profile is live and the
    horoscope isn't private (or their interest was accepted)."""
    if viewer_role == "ADMIN" or p.user_id == viewer_id:
        return True
    if viewer_role != "CUSTOMER" or p.status != "APPROVED" or active_membership(db, viewer_id) is None:
        return False
    mine = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == viewer_id))
    if mine is None or not mine.gender or p.gender != _wanted_gender(mine):
        return False
    return not p.horoscope_private or _accepted_between(db, viewer_id, mine.id, p)


def unlock_contact(db: Session, user_id: int, profile_id: int) -> dict:
    viewer = _my_profile(db, user_id)
    p = _target(db, user_id, viewer, profile_id)
    c = _contact(db, user_id, viewer, p)
    if c["state"] == "LOCKED":
        raise membership_required("Get a membership to see contact numbers")
    if c["state"] == "LIMIT_REACHED":
        raise AppError(403, "CONTACT_LIMIT", f"You've used all {c['limit']} contacts in your plan. Upgrade for more.")
    if c["state"] == "CAN_UNLOCK":
        m, _ = active_membership(db, user_id)
        db.add(ContactView(user_id=user_id, profile_id=p.id, membership_id=m.id))
        db.commit()
        log.info("MATCHING", f"User #{user_id} unlocked the contact of profile {p.profile_code}")
    return _contact(db, user_id, viewer, p)


def send_interest(db: Session, user_id: int, profile_id: int) -> dict:
    viewer = _my_profile(db, user_id)
    p = _target(db, user_id, viewer, profile_id)
    existing = db.scalar(select(Interest).where(Interest.from_user_id == user_id, Interest.to_profile_id == p.id))
    if existing is not None:
        return {"status": existing.status, "message": "You've already sent an interest"}
    if p.user_id:
        reverse = db.scalar(
            select(Interest).where(
                Interest.from_user_id == p.user_id, Interest.to_profile_id == viewer.id, Interest.status == "PENDING"
            )
        )
        if reverse is not None:
            respond(db, user_id, reverse.id, "ACCEPTED")
            return {"status": "ACCEPTED", "message": f"{p.name} had already sent you an interest. You're connected!"}
    current = active_membership(db, user_id)
    if current is None:
        raise membership_required("Get a membership to send interests")
    m, plan = current
    if plan.interest_limit is not None and usage(db, m)["interests_used"] >= plan.interest_limit:
        raise AppError(403, "INTEREST_LIMIT", f"You've sent all {plan.interest_limit} interests in your plan.")
    db.add(Interest(from_user_id=user_id, to_profile_id=p.id, status="PENDING"))
    if p.user_id:
        notify(db, p.user_id, "INTEREST_RECEIVED", f"{_short(viewer)} sent you an interest", "Reply within 7 days.")
    db.commit()
    log.info("MATCHING", f"User #{user_id} sent an interest to {p.profile_code}")
    return {"status": "PENDING", "message": f"Interest sent to {p.name}"}


def respond(db: Session, user_id: int, interest_id: int, decision: str) -> dict:
    mine = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == user_id))
    i = db.scalar(select(Interest).where(Interest.id == interest_id).with_for_update())
    if i is None or mine is None or i.to_profile_id != mine.id:
        raise not_found("Interest not found")
    if i.status != "PENDING":
        raise conflict(f"You've already {i.status.lower()} this interest")
    i.status, i.responded_at = decision, utcnow()
    if decision == "ACCEPTED":
        notify(
            db,
            i.from_user_id,
            "INTEREST_ACCEPTED",
            f"{_full(mine)} accepted your interest",
            "You can now call or WhatsApp the family.",
        )
    db.commit()
    log.info("MATCHING", f"Interest #{i.id} {decision.lower()} by user #{user_id}")
    return {"status": i.status, "message": "Accepted" if decision == "ACCEPTED" else "Declined"}


def interests(db: Session, user_id: int, box: str, limit: int, offset: int) -> dict:
    viewer = _my_profile(db, user_id)  # also checks the membership
    sender = CustomerProfile.__table__.alias("sender")
    received_q = (
        select(Interest, sender.c.id.label("other_profile_id"))
        .join(sender, sender.c.user_id == Interest.from_user_id)
        .where(Interest.to_profile_id == viewer.id)
    )
    sent_q = select(Interest, Interest.to_profile_id.label("other_profile_id")).where(Interest.from_user_id == user_id)
    tabs = {
        "received": received_q.where(Interest.status != "DECLINED"),
        "sent": sent_q,
        "accepted": received_q.where(Interest.status == "ACCEPTED").union_all(
            sent_q.where(Interest.status == "ACCEPTED")
        ),
    }
    # The three tab counts ride along with the page in one query; an empty page asks for them alone.
    tab_counts = [
        select(func.count()).select_from(q.subquery()).scalar_subquery().label(f"n_{name}") for name, q in tabs.items()
    ]
    sub = tabs[box].subquery()
    rows = db.execute(select(sub, *tab_counts).order_by(sub.c.created_at.desc()).limit(limit).offset(offset)).all()
    n = rows[0]._mapping if rows else db.execute(select(*tab_counts)).one()._mapping
    other_ids = [r._mapping["other_profile_id"] for r in rows]
    profiles = (
        {p.id: p for p in db.scalars(select(CustomerProfile).where(CustomerProfile.id.in_(other_ids)))}
        if other_ids
        else {}
    )
    cards = {c["id"]: c for c in _cards(db, viewer, user_id, list(profiles.values()))} if profiles else {}
    out = []
    for r in rows:
        m = r._mapping
        other = profiles.get(m["other_profile_id"])
        if other is None:
            continue
        direction = "RECEIVED" if m["from_user_id"] != user_id else "SENT"
        contact = None
        if m["status"] == "ACCEPTED":
            contact = {"phone": other.contact_phone, "person": other.contact_person}
        out.append(
            {
                "id": m["id"],
                "status": m["status"],
                "direction": direction,
                "created_at": m["created_at"],
                "responded_at": m["responded_at"],
                "profile": cards[other.id],
                "contact": contact,
            }
        )

    counts = {name: n[f"n_{name}"] or 0 for name in tabs}
    return {"data": out, "total": counts[box], "counts": counts}


def shortlist(db: Session, user_id: int, profile_id: int, on: bool) -> dict:
    viewer = _my_profile(db, user_id)
    if on:
        _target(db, user_id, viewer, profile_id)
        if db.get(Shortlist, (user_id, profile_id)) is None:
            db.add(Shortlist(user_id=user_id, profile_id=profile_id))
    else:
        row = db.get(Shortlist, (user_id, profile_id))
        if row is not None:
            db.delete(row)
    db.commit()
    return {"shortlisted": on}


def block(db: Session, user_id: int, profile_id: int, reason: str | None, report: bool) -> dict:
    p = db.get(CustomerProfile, profile_id)
    if p is None:
        raise not_found("Profile not found")
    if p.user_id == user_id:
        raise bad_request("You can't block your own profile")
    row = db.get(ProfileBlock, (user_id, profile_id))
    if row is None:
        db.add(ProfileBlock(user_id=user_id, profile_id=profile_id, reason=reason, reported=report))
    else:
        row.reason, row.reported = reason or row.reason, row.reported or report
    if report:
        notify_admins(
            db, "PROFILE_REPORTED", "Profile reported", f"{p.profile_code} was reported: {reason or 'no reason given'}"
        )
    db.commit()
    log.warn("MATCHING", f"User #{user_id} {'reported' if report else 'blocked'} profile {p.profile_code}")
    return {"blocked": True}
