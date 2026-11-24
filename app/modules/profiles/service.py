"""The real work behind matrimony profiles.

Life of a profile:
  Customer: fills in (DRAFT, saved as often as they like) -> photos -> accepts Terms
            -> submits (SUBMITTED) -> Admin APPROVES, or REJECTS with a reason (they fix and
            submit again). Editing an APPROVED profile sends it back to SUBMITTED.
  Admin:    "Direct Upload" creates a complete profile, APPROVED at once, with no login yet.
            When that person signs up with OTP on the profile's contact phone, it becomes theirs.
"""

import secrets
from datetime import datetime

from pydantic.alias_generators import to_camel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import storage
from app.errors import bad_request, conflict, forbidden, not_found
from app.logger import log, mask_phone
from app.models import CustomerProfile, ProfilePhoto, User, utcnow
from app.modules.notifications.service import notify, notify_admins

# Required before a profile can be submitted or created by Admin (all marked * in the design).
# time_of_birth, sub_caste, gothram and city are optional.
REQUIRED = [
    "surname", "name", "gender", "date_of_birth", "birthplace", "height_cm", "nakshatram", "sign",
    "complexion", "rasi", "fairness", "marital_status", "religion", "caste",
    "employed_at", "qualification", "annual_income", "profession", "current_address",
    "father_name", "father_occupation", "mother_name", "mother_occupation", "siblings_count",
    "native_place", "family_address", "contact_phone", "preference_1", "preference_2",
]
FIELDS = REQUIRED + ["time_of_birth", "sub_caste", "gothram", "city", "siblings_details"]
MAX_PHOTOS = 5
MAX_PHOTO_BYTES = 5 * 1024 * 1024


# ===========================================================================
# Creating, finding, describing
# ===========================================================================

def new_profile(db: Session, **values) -> CustomerProfile:
    """Adds a profile and gives it its code (HP + id, e.g. HP000123). Doesn't commit."""
    p = CustomerProfile(profile_code="NEW" + secrets.token_hex(4), **values)
    db.add(p)
    db.flush()  # sends the INSERT so p.id is known
    p.profile_code = f"HP{p.id:06d}"
    return p


def link_or_create_for_customer(db: Session, user: User) -> CustomerProfile:
    """A customer just signed up. If Admin already made a profile for this phone (and it
    has no login yet), it becomes theirs; otherwise they get a new, empty profile.
    Doesn't commit: it's part of the sign-up transaction."""
    waiting = db.scalars(select(CustomerProfile).where(
        CustomerProfile.contact_phone == user.phone, CustomerProfile.user_id.is_(None)).with_for_update()).all()
    if len(waiting) == 1:
        p = waiting[0]
        p.user_id = user.id
        log.success("PROFILES", f"Profile {p.profile_code} (made by Admin) linked to {user.name}, "
                                f"who just signed up with {mask_phone(user.phone)}")
        return p
    if len(waiting) > 1:  # e.g. one parent's phone on two children's profiles: Admin decides
        log.warn("PROFILES", f"{len(waiting)} profiles wait for {mask_phone(user.phone)}; not linking any "
                             "automatically. Admin can link the right one.")
    return new_profile(db, user_id=user.id, name=user.name, contact_phone=user.phone, source="APP")


def get_profile(db: Session, profile_id: int, lock: bool = False) -> CustomerProfile:
    query = select(CustomerProfile).where(CustomerProfile.id == profile_id)
    p = db.scalar(query.with_for_update() if lock else query)
    if p is None:
        raise not_found("Profile not found")
    return p


def get_my_profile(db: Session, user_id: int, lock: bool = False) -> CustomerProfile:
    query = select(CustomerProfile).where(CustomerProfile.user_id == user_id)
    p = db.scalar(query.with_for_update() if lock else query)
    if p is None:
        raise not_found("You don't have a profile yet")
    return p


def _photos(db: Session, profile_id: int) -> list[ProfilePhoto]:
    return list(db.scalars(select(ProfilePhoto).where(ProfilePhoto.profile_id == profile_id)
                           .order_by(ProfilePhoto.position)))


def missing_fields(p: CustomerProfile, photo_count: int, needs_terms: bool) -> list[str]:
    """What still has to be filled in, as the field names the app sends (camelCase)."""
    missing = [f for f in REQUIRED if getattr(p, f) in (None, "")]
    if (p.siblings_count or 0) > 0 and not p.siblings_details:
        missing.append("siblings_details")
    if photo_count == 0:
        missing.append("photos")
    if needs_terms and p.terms_accepted_at is None:
        missing.append("terms_accepted")
    return [to_camel(f) for f in missing]


def profile_dict(db: Session, p: CustomerProfile) -> dict:
    photos = _photos(db, p.id)
    missing = missing_fields(p, len(photos), needs_terms=p.source == "APP")
    return {
        **{f: getattr(p, f) for f in FIELDS},
        "id": p.id, "profile_code": p.profile_code, "status": p.status, "status_note": p.status_note,
        "source": p.source, "user_id": p.user_id, "missing_fields": missing, "is_complete": not missing,
        "photos": [{"id": ph.id, "position": ph.position, "content_type": ph.content_type,
                    "size_bytes": ph.size_bytes, "url": f"/api/v1/profiles/{p.id}/photos/{ph.id}"}
                   for ph in photos],
        "terms_accepted_at": p.terms_accepted_at, "submitted_at": p.submitted_at,
        "approved_at": p.approved_at, "created_at": p.created_at, "updated_at": p.updated_at,
    }


def summary(db: Session, user_id: int) -> dict | None:
    """The short version for GET /me."""
    p = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == user_id))
    if p is None:
        return None
    photos = len(_photos(db, p.id))
    return {"id": p.id, "profile_code": p.profile_code, "status": p.status, "name": p.name,
            "is_complete": not missing_fields(p, photos, needs_terms=p.source == "APP")}


# ===========================================================================
# Changing a profile
# ===========================================================================

def _back_to_review(p: CustomerProfile, why: str) -> None:
    """A customer changed an approved profile: Admin checks it again."""
    if p.status == "APPROVED":
        p.status, p.submitted_at = "SUBMITTED", utcnow()
        log.info("PROFILES", f"Profile {p.profile_code} changed by its owner ({why}): back to Admin for review")


def update_profile(db: Session, p: CustomerProfile, changes: dict, by_admin: bool) -> dict:
    if "name" in changes and not changes["name"]:
        raise bad_request("Some fields are invalid", [{"field": "name", "message": "Name can't be empty"}])
    if not changes:
        return profile_dict(db, p)
    for field, value in changes.items():
        setattr(p, field, value)
    if not by_admin:
        _back_to_review(p, "details edited")
    db.commit()
    log.info("PROFILES", f"Profile {p.profile_code} updated by {'Admin' if by_admin else 'its owner'}: "
                         f"{', '.join(to_camel(f) for f in changes)}")
    return profile_dict(db, p)


def accept_terms(db: Session, p: CustomerProfile, version: str) -> dict:
    p.terms_accepted_at, p.terms_version = utcnow(), version
    db.commit()
    log.success("PROFILES", f"Profile {p.profile_code}: Terms (version {version}) accepted")
    return profile_dict(db, p)


def submit(db: Session, p: CustomerProfile) -> dict:
    if p.status == "SUBMITTED":
        return profile_dict(db, p)  # already waiting: safe to press twice
    if p.status in ("APPROVED", "HIDDEN"):
        raise conflict(f"This profile is {p.status.lower()}; there's nothing to submit")
    missing = missing_fields(p, len(_photos(db, p.id)), needs_terms=True)
    if missing:
        raise bad_request(f"Fill in {len(missing)} more item{'s' if len(missing) > 1 else ''} before submitting",
                          [{"field": f, "message": "Required"} for f in missing])
    p.status, p.status_note, p.submitted_at = "SUBMITTED", None, utcnow()
    notify_admins(db, "PROFILE_SUBMITTED", "Profile waiting for review", f"{p.name} ({p.profile_code}) submitted their profile.")
    db.commit()
    log.success("PROFILES", f"Profile {p.profile_code} ({p.name}) submitted: waiting for Admin review")
    return profile_dict(db, p)


# ===========================================================================
# Admin
# ===========================================================================

def admin_create(db: Session, admin_id: int, data: dict) -> dict:
    """Direct Upload: a complete profile made by Haldi staff, approved at once.
    Photos are added right after (one request each)."""
    missing = [f for f in REQUIRED if data.get(f) in (None, "")]
    if (data.get("siblings_count") or 0) > 0 and not data.get("siblings_details"):
        missing.append("siblings_details")
    if missing:
        raise bad_request("Some required fields are empty",
                          [{"field": to_camel(f), "message": "Required"} for f in missing])
    owner = db.scalar(select(User).where(User.phone == data["contact_phone"], User.role == "CUSTOMER"))
    if owner is not None and db.scalar(select(CustomerProfile.id).where(CustomerProfile.user_id == owner.id)):
        raise conflict(f"{owner.name} already has an account and a profile with this phone. Edit that profile instead.")
    now = utcnow()
    p = new_profile(db, **data, source="ADMIN", created_by_id=admin_id, status="APPROVED",
                    approved_at=now, approved_by_id=admin_id)
    db.commit()
    log.success("PROFILES", f"Admin #{admin_id} created profile {p.profile_code} for {p.name} "
                            f"({mask_phone(p.contact_phone)}), approved")
    return profile_dict(db, p)


def set_status(db: Session, admin_id: int, p: CustomerProfile, status: str, note: str | None) -> dict:
    if status == "APPROVED" and p.source == "APP":
        missing = missing_fields(p, len(_photos(db, p.id)), needs_terms=True)
        if missing:
            raise conflict(f"Can't approve: {len(missing)} required item(s) are empty ({', '.join(missing[:5])})")
    p.status, p.status_note = status, (note.strip() if note else None)
    if status == "APPROVED":
        p.approved_at, p.approved_by_id = utcnow(), admin_id
    if p.user_id is not None:
        messages = {
            "APPROVED": ("Your profile is approved", "Your Haldi Matrimony profile is now live."),
            "REJECTED": ("Your profile needs changes", p.status_note or "Please check your profile and submit again."),
            "HIDDEN": ("Your profile is hidden", p.status_note or "Contact Haldi Matrimony support for details."),
        }
        notify(db, p.user_id, f"PROFILE_{status}", *messages[status])
    db.commit()
    log.success("PROFILES", f"Admin #{admin_id} set profile {p.profile_code} ({p.name}) to {status}"
                            + (f": {p.status_note}" if p.status_note else ""))
    return profile_dict(db, p)


def list_profiles(db: Session, *, status: str | None, q: str | None, gender: str | None,
                  religion: str | None, source: str | None, limit: int, offset: int) -> tuple[list[dict], int]:
    photo_count = (select(func.count(ProfilePhoto.id)).where(ProfilePhoto.profile_id == CustomerProfile.id)
                   .correlate(CustomerProfile).scalar_subquery())
    query = select(CustomerProfile, photo_count.label("photo_count"))
    if status:
        query = query.where(CustomerProfile.status == status)
    if gender:
        query = query.where(CustomerProfile.gender == gender)
    if religion:
        query = query.where(CustomerProfile.religion == religion)
    if source:
        query = query.where(CustomerProfile.source == source)
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.where(or_(CustomerProfile.name.ilike(term), CustomerProfile.surname.ilike(term),
                                CustomerProfile.profile_code.ilike(term), CustomerProfile.contact_phone.ilike(term),
                                CustomerProfile.caste.ilike(term)))
    rows = db.execute(query.order_by(CustomerProfile.id.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    data = [{"id": p.id, "profile_code": p.profile_code, "status": p.status, "source": p.source,
             "surname": p.surname, "name": p.name, "gender": p.gender, "date_of_birth": p.date_of_birth,
             "religion": p.religion, "caste": p.caste, "current_address": p.current_address,
             "contact_phone": p.contact_phone, "photo_count": n, "has_login": p.user_id is not None,
             "created_at": p.created_at} for p, n in rows]
    return data, total


# ===========================================================================
# Photos
# ===========================================================================

def _image_type(data: bytes) -> tuple[str, str] | None:
    """What kind of image this really is, from its first bytes (not from the file name)."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def add_photo(db: Session, p: CustomerProfile, data: bytes, by_admin: bool) -> dict:
    count = db.scalar(select(func.count()).select_from(ProfilePhoto).where(ProfilePhoto.profile_id == p.id)) or 0
    if count >= MAX_PHOTOS:
        raise conflict(f"A profile can have at most {MAX_PHOTOS} photos. Delete one first.")
    if len(data) > MAX_PHOTO_BYTES:
        raise bad_request("The photo must be smaller than 5 MB")
    if not data:
        raise bad_request("The file is empty")
    kind = _image_type(data)
    if kind is None:
        raise bad_request("Only photos can be uploaded (JPEG, PNG or WEBP)")
    content_type, ext = kind

    key = f"profiles/{p.id}/{secrets.token_hex(12)}.{ext}"
    storage.save(key, data)
    try:
        db.add(ProfilePhoto(profile_id=p.id, storage_key=key, content_type=content_type,
                            size_bytes=len(data), position=count + 1))
        if not by_admin:
            _back_to_review(p, "photo added")
        db.commit()
    except Exception:
        db.rollback()
        storage.delete(key)  # don't leave an orphan file behind
        raise
    log.success("PROFILES", f"Photo {count + 1} of {MAX_PHOTOS} added to profile {p.profile_code} "
                            f"({len(data) // 1024} KB, {content_type})")
    return profile_dict(db, p)


def delete_photo(db: Session, p: CustomerProfile, photo_id: int) -> dict:
    photo = db.scalar(select(ProfilePhoto).where(ProfilePhoto.id == photo_id, ProfilePhoto.profile_id == p.id))
    if photo is None:
        raise not_found("Photo not found")
    key = photo.storage_key
    db.delete(photo)
    db.flush()
    for i, ph in enumerate(_photos(db, p.id), start=1):  # keep positions 1, 2, 3… with no gaps
        ph.position = i
    db.commit()
    storage.delete(key)
    log.info("PROFILES", f"Photo removed from profile {p.profile_code}")
    return profile_dict(db, p)


def read_photo(db: Session, viewer_id: int, viewer_role: str, profile_id: int, photo_id: int) -> tuple[bytes, str]:
    """Only the profile's owner and Admins can see its photos (for now; matching rules come later)."""
    p = get_profile(db, profile_id)
    if viewer_role != "ADMIN" and p.user_id != viewer_id:
        raise forbidden("You can't see this photo")
    photo = db.scalar(select(ProfilePhoto).where(ProfilePhoto.id == photo_id, ProfilePhoto.profile_id == p.id))
    data = storage.read(photo.storage_key) if photo else None
    if data is None:
        raise not_found("Photo not found")
    return data, photo.content_type
