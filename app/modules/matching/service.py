from datetime import date, timedelta

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.errors import AppError, bad_request, conflict, not_found
from app.logger import log
from app.models import (
    ContactView,
    CustomerProfile,
    Interest,
    ProfileBlock,
    ProfilePhoto,
    Shortlist,
    User,
    utcnow,
)
from app.modules.matching import horoscope
from app.modules.membership.service import active_membership, usage
from app.modules.notifications.service import notify, notify_admins

CANDIDATE_POOL = 300
NEW_DAYS = 7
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
        checks.append(_place_matches(other.city, _csv(viewer.pref_locations)))
    if _csv(viewer.pref_education):
        checks.append(other.education_field in _csv(viewer.pref_education))
    if _csv(viewer.pref_marital_status):
        checks.append(other.marital_status in _csv(viewer.pref_marital_status))
    if viewer.religion and other.religion:
        checks.append(viewer.religion == other.religion)
    if viewer.mother_tongue and other.mother_tongue:
        checks.append(viewer.mother_tongue.strip().lower() == other.mother_tongue.strip().lower())
    if (other.pref_age_min or other.pref_age_max) and viewer_age is not None:
        checks.append((other.pref_age_min or 0) <= viewer_age <= (other.pref_age_max or 200))
    if _csv(other.pref_communities):
        checks.append(_community_matches(viewer.caste, _csv(other.pref_communities)))
    met, total = sum(checks), len(checks)
    if total == 0:
        return 70, 0, 0
    return max(40, round(100 * met / total)), met, total


def _my_profile(db: Session, user_id: int) -> CustomerProfile:
    p = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == user_id))
    if p is None or not p.gender:
        raise AppError(409, "PROFILE_INCOMPLETE", "Add your basic details (including gender) to see matches")
    return p


def _visible(viewer: CustomerProfile, user_id: int):
    blocked = exists().where(ProfileBlock.user_id == user_id, ProfileBlock.profile_id == CustomerProfile.id)
    return and_(
        CustomerProfile.status == "APPROVED",
        CustomerProfile.id != viewer.id,
        CustomerProfile.gender != viewer.gender,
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


def _interest_maps(db: Session, user_id: int, my_profile_id: int, ids: list[int]) -> tuple[dict, dict]:
    if not ids:
        return {}, {}
    sent = dict(
        db.execute(
            select(Interest.to_profile_id, Interest.status).where(
                Interest.from_user_id == user_id, Interest.to_profile_id.in_(ids)
            )
        ).all()
    )
    received = dict(
        db.execute(
            select(CustomerProfile.id, Interest.status)
            .join(Interest, Interest.from_user_id == CustomerProfile.user_id)
            .where(Interest.to_profile_id == my_profile_id, CustomerProfile.id.in_(ids))
        ).all()
    )
    return sent, received


def _cards(db: Session, viewer: CustomerProfile, user_id: int, profiles: list[CustomerProfile], member: bool) -> list:
    ids = [p.id for p in profiles]
    photos = _first_photos(db, ids)
    shortlisted = set(
        db.scalars(select(Shortlist.profile_id).where(Shortlist.user_id == user_id, Shortlist.profile_id.in_(ids)))
    ) if ids else set()  # fmt: skip
    sent, received = _interest_maps(db, user_id, viewer.id, ids)
    new_since = utcnow() - timedelta(days=NEW_DAYS)
    cards = []
    for p in profiles:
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
                "caste": p.caste,
                "mother_tongue": p.mother_tongue,
                "verified": True,
                "is_new": bool(p.approved_at and p.approved_at >= new_since),
                "match_percent": pct,
                "gunas": horoscope.for_pair(viewer, p),
                "preferences_met": met,
                "preferences_checked": total,
                "photo_url": _photo_url(p.id, photos.get(p.id)),
                "photo_blurred": p.blur_photos and not member,
                "shortlisted": p.id in shortlisted,
                "interest_sent": sent.get(p.id),
                "interest_received": received.get(p.id),
            }
        )
    return cards


def matches(db: Session, user_id: int, tab: str, limit: int, offset: int) -> dict:
    viewer = _my_profile(db, user_id)
    member = active_membership(db, user_id) is not None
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
    new_today = (
        db.scalar(
            select(func.count())
            .select_from(CustomerProfile)
            .where(_visible(viewer, user_id), CustomerProfile.approved_at >= utcnow() - timedelta(days=1))
        )
        or 0
    )
    return {"data": _cards(db, viewer, user_id, page, member), "total": len(pool), "new_today": new_today}


def search(db: Session, user_id: int, f: dict, limit: int, offset: int) -> dict:
    viewer = _my_profile(db, user_id)
    member = active_membership(db, user_id) is not None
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
        query = query.where(or_(*[CustomerProfile.city.ilike(f"%{t}%") for t in tokens]))
    if f.get("education"):
        query = query.where(CustomerProfile.education_field.in_(f["education"]))
    if f.get("marital_status"):
        query = query.where(CustomerProfile.marital_status.in_(f["marital_status"]))
    ordered = query.order_by(CustomerProfile.approved_at.desc().nullslast())
    if f.get("min_gunas"):
        pool = [
            p
            for p in db.scalars(ordered.limit(CANDIDATE_POOL))
            if (horoscope.for_pair(viewer, p) or 0) >= f["min_gunas"]
        ]
        return {"data": _cards(db, viewer, user_id, pool[offset : offset + limit], member), "total": len(pool)}
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = list(db.scalars(ordered.limit(limit).offset(offset)))
    return {"data": _cards(db, viewer, user_id, rows, member), "total": total}


def _target(db: Session, user_id: int, profile_id: int) -> CustomerProfile:
    p = db.get(CustomerProfile, profile_id)
    owner = db.get(User, p.user_id) if p and p.user_id else None
    blocked = db.get(ProfileBlock, (user_id, profile_id)) is not None
    if p is None or p.status != "APPROVED" or (owner and owner.status != "ACTIVE") or blocked:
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
    p = _target(db, user_id, profile_id)
    member = active_membership(db, user_id) is not None
    accepted = _accepted_between(db, user_id, viewer.id, p)
    card = _cards(db, viewer, user_id, [p], member)[0]
    photos = db.scalars(
        select(ProfilePhoto.id).where(ProfilePhoto.profile_id == p.id).order_by(ProfilePhoto.position)
    ).all()
    owner = db.get(User, p.user_id) if p.user_id else None
    horoscope_hidden = p.horoscope_private and not accepted
    income_hidden = p.hide_income and not member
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
        "annual_income": None if income_hidden else p.annual_income,
        "income_hidden": income_hidden,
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


def unlock_contact(db: Session, user_id: int, profile_id: int) -> dict:
    viewer = _my_profile(db, user_id)
    p = _target(db, user_id, profile_id)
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
    p = _target(db, user_id, profile_id)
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
    viewer = _my_profile(db, user_id)
    member = active_membership(db, user_id) is not None
    sender = CustomerProfile.__table__.alias("sender")
    received_q = (
        select(Interest, sender.c.id.label("other_profile_id"))
        .join(sender, sender.c.user_id == Interest.from_user_id)
        .where(Interest.to_profile_id == viewer.id)
    )
    sent_q = select(Interest, Interest.to_profile_id.label("other_profile_id")).where(Interest.from_user_id == user_id)
    if box == "received":
        query = received_q.where(Interest.status != "DECLINED")
    elif box == "sent":
        query = sent_q
    else:
        query = received_q.where(Interest.status == "ACCEPTED").union_all(sent_q.where(Interest.status == "ACCEPTED"))
    sub = query.subquery()
    rows = db.execute(select(sub).order_by(sub.c.created_at.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(sub)) or 0
    other_ids = [r[-1] for r in rows]
    profiles = {p.id: p for p in db.scalars(select(CustomerProfile).where(CustomerProfile.id.in_(other_ids)))}
    cards = {c["id"]: c for c in _cards(db, viewer, user_id, list(profiles.values()), member)}
    out = []
    for r in rows:
        m = r._mapping
        other = profiles.get(r[-1])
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
    counts = {
        "received": db.scalar(
            select(func.count()).select_from(received_q.where(Interest.status != "DECLINED").subquery())
        )
        or 0,
        "sent": db.scalar(select(func.count()).select_from(sent_q.subquery())) or 0,
        "accepted": db.scalar(
            select(func.count()).select_from(
                received_q.where(Interest.status == "ACCEPTED")
                .union_all(sent_q.where(Interest.status == "ACCEPTED"))
                .subquery()
            )
        )
        or 0,
    }
    return {"data": out, "total": total, "counts": counts}


def shortlist(db: Session, user_id: int, profile_id: int, on: bool) -> dict:
    _my_profile(db, user_id)
    if on:
        _target(db, user_id, profile_id)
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
