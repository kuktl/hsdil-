import secrets

from pydantic.alias_generators import to_camel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.errors import bad_request, conflict, forbidden, not_found
from app.integrations import storage
from app.logger import log, mask_phone
from app.models import CustomerProfile, ProfilePhoto, User, utcnow
from app.modules.matching.service import tags
from app.modules.notifications.service import notify, notify_admins, notify_new_match

# What the app's six steps ask for before a profile can be submitted.
REQUIRED = [
    "name",
    "gender",
    "date_of_birth",
    "height_cm",
    "mother_tongue",
    "marital_status",
    "religion",
    "caste",
    "city",
    "father_occupation",
    "mother_occupation",
    "native_place",
    "qualification",
    "profession",
    "contact_phone",
]
FIELDS = [
    *REQUIRED,
    "surname", "time_of_birth", "birthplace", "nakshatram", "rasi", "sign", "complexion", "fairness",
    "sub_caste", "gothram", "employed_at", "annual_income", "current_address", "father_name", "mother_name",
    "siblings_count", "siblings_details", "family_address", "preference_1", "preference_2", "profile_for",
    "diet", "about", "family_type", "family_values", "contact_person", "education_field", "college", "dosham",
    "hide_income", "horoscope_private", "blur_photos", "pref_age_min", "pref_age_max", "pref_height_min_cm",
    "pref_height_max_cm", "pref_communities", "pref_locations", "pref_education", "pref_marital_status",
    "country", "job_sector",
]  # fmt: skip
SWITCHES = ("hide_income", "horoscope_private", "blur_photos")
MAX_PHOTOS = 6
MAX_PHOTO_BYTES = 5 * 1024 * 1024


def new_profile(db: Session, **values) -> CustomerProfile:
    p = CustomerProfile(profile_code="NEW" + secrets.token_hex(4), **values)
    db.add(p)
    db.flush()
    p.profile_code = f"HP{p.id:06d}"
    return p


def link_or_create_for_customer(db: Session, user: User) -> CustomerProfile:
    waiting = db.scalars(
        select(CustomerProfile)
        .where(CustomerProfile.contact_phone == user.phone, CustomerProfile.user_id.is_(None))
        .with_for_update()
    ).all()
    if len(waiting) == 1:
        p = waiting[0]
        p.user_id = user.id
        log.success(
            "PROFILES",
            f"Profile {p.profile_code} (made by Admin) linked to {user.name}, "
            f"who just signed up with {mask_phone(user.phone)}",
        )
        return p
    if len(waiting) > 1:
        log.warn(
            "PROFILES",
            f"{len(waiting)} profiles wait for {mask_phone(user.phone)}; not linking any "
            "automatically. Admin can link the right one.",
        )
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
    return list(
        db.scalars(select(ProfilePhoto).where(ProfilePhoto.profile_id == profile_id).order_by(ProfilePhoto.position))
    )


def missing_fields(p: CustomerProfile, photo_count: int, needs_terms: bool) -> list[str]:
    missing = [f for f in REQUIRED if getattr(p, f) in (None, "")]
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
        "id": p.id,
        "profile_code": p.profile_code,
        "status": p.status,
        "status_note": p.status_note,
        "source": p.source,
        "user_id": p.user_id,
        "missing_fields": missing,
        "is_complete": not missing,
        "has_horoscope": bool(p.horoscope_key),
        "photos": [
            {
                "id": ph.id,
                "position": ph.position,
                "content_type": ph.content_type,
                "size_bytes": ph.size_bytes,
                "url": f"/api/v1/profiles/{p.id}/photos/{ph.id}",
            }
            for ph in photos
        ],
        "terms_accepted_at": p.terms_accepted_at,
        "submitted_at": p.submitted_at,
        "approved_at": p.approved_at,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
    }


def summary(db: Session, user_id: int) -> dict | None:
    photo_count = (
        select(func.count()).select_from(ProfilePhoto).where(ProfilePhoto.profile_id == CustomerProfile.id)
    ).scalar_subquery()
    row = db.execute(select(CustomerProfile, photo_count).where(CustomerProfile.user_id == user_id)).first()
    if row is None:
        return None
    p, photos = row
    return {
        "id": p.id,
        "profile_code": p.profile_code,
        "status": p.status,
        "name": p.name,
        "is_complete": not missing_fields(p, photos, needs_terms=p.source == "APP"),
    }


def _back_to_review(p: CustomerProfile, why: str) -> None:
    if p.status == "APPROVED":
        p.status, p.submitted_at = "SUBMITTED", utcnow()
        log.info("PROFILES", f"Profile {p.profile_code} changed by its owner ({why}): back to Admin for review")


def update_profile(db: Session, p: CustomerProfile, changes: dict, by_admin: bool) -> dict:
    if "name" in changes and not changes["name"]:
        raise bad_request("Some fields are invalid", [{"field": "name", "message": "Name can't be empty"}])
    if not changes:
        return profile_dict(db, p)
    for field, value in changes.items():
        setattr(p, field, bool(value) if field in SWITCHES else value)
    if not by_admin:
        _back_to_review(p, "details edited")
    db.commit()
    log.info(
        "PROFILES",
        f"Profile {p.profile_code} updated by {'Admin' if by_admin else 'its owner'}: "
        f"{', '.join(to_camel(f) for f in changes)}",
    )
    return profile_dict(db, p)


def accept_terms(db: Session, p: CustomerProfile, version: str) -> dict:
    p.terms_accepted_at, p.terms_version = utcnow(), version
    db.commit()
    log.success("PROFILES", f"Profile {p.profile_code}: Terms (version {version}) accepted")
    return profile_dict(db, p)


def submit(db: Session, p: CustomerProfile) -> dict:
    if p.status == "SUBMITTED":
        return profile_dict(db, p)
    if p.status in ("APPROVED", "HIDDEN"):
        raise conflict(f"This profile is {p.status.lower()}; there's nothing to submit")
    missing = missing_fields(p, len(_photos(db, p.id)), needs_terms=True)
    if missing:
        raise bad_request(
            f"Fill in {len(missing)} more item{'s' if len(missing) > 1 else ''} before submitting",
            [{"field": f, "message": "Required"} for f in missing],
        )
    p.status, p.status_note, p.submitted_at = "SUBMITTED", None, utcnow()
    notify_admins(
        db, "PROFILE_SUBMITTED", "Profile waiting for review", f"{p.name} ({p.profile_code}) submitted their profile."
    )
    db.commit()
    log.success("PROFILES", f"Profile {p.profile_code} ({p.name}) submitted: waiting for Admin review")
    return profile_dict(db, p)


def admin_create(db: Session, admin_id: int, data: dict) -> dict:
    missing = [f for f in REQUIRED if data.get(f) in (None, "")]
    if missing:
        raise bad_request(
            "Some required fields are empty", [{"field": to_camel(f), "message": "Required"} for f in missing]
        )
    owner = db.scalar(select(User).where(User.phone == data["contact_phone"], User.role == "CUSTOMER"))
    if owner is not None and db.scalar(select(CustomerProfile.id).where(CustomerProfile.user_id == owner.id)):
        raise conflict(f"{owner.name} already has an account and a profile with this phone. Edit that profile instead.")
    now = utcnow()
    p = new_profile(
        db, **data, source="ADMIN", created_by_id=admin_id, status="APPROVED", approved_at=now, approved_by_id=admin_id
    )
    db.commit()
    log.success(
        "PROFILES",
        f"Admin #{admin_id} created profile {p.profile_code} for {p.name} "
        f"({mask_phone(p.contact_phone)}), approved",
    )
    return profile_dict(db, p)


def set_status(db: Session, admin_id: int, p: CustomerProfile, status: str, note: str | None) -> dict:
    if status == "APPROVED" and p.source == "APP":
        missing = missing_fields(p, len(_photos(db, p.id)), needs_terms=True)
        if missing:
            raise conflict(f"Can't approve: {len(missing)} required item(s) are empty ({', '.join(missing[:5])})")
    first_approval = status == "APPROVED" and p.approved_at is None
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
    if first_approval and p.gender:
        # "Get alerts": members following one of this profile's categories hear about it.
        who = "bride" if p.gender == "FEMALE" else "groom"
        notify_new_match(
            db,
            p.id,
            p.gender,
            tags(p),
            f"New {who} in your alerts",
            f"{p.name}, {p.profession or 'just joined'}{', ' + p.city if p.city else ''}. Open Haldi to see them.",
        )
    db.commit()
    log.success(
        "PROFILES",
        f"Admin #{admin_id} set profile {p.profile_code} ({p.name}) to {status}"
        + (f": {p.status_note}" if p.status_note else ""),
    )
    return profile_dict(db, p)


def list_profiles(
    db: Session,
    *,
    status: str | None,
    q: str | None,
    gender: str | None,
    religion: str | None,
    source: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict], int]:
    photo_count = (
        select(func.count(ProfilePhoto.id))
        .where(ProfilePhoto.profile_id == CustomerProfile.id)
        .correlate(CustomerProfile)
        .scalar_subquery()
    )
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
        query = query.where(
            or_(
                CustomerProfile.name.ilike(term),
                CustomerProfile.surname.ilike(term),
                CustomerProfile.profile_code.ilike(term),
                CustomerProfile.contact_phone.ilike(term),
                CustomerProfile.caste.ilike(term),
            )
        )
    rows = db.execute(query.order_by(CustomerProfile.id.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    data = [
        {
            "id": p.id,
            "profile_code": p.profile_code,
            "status": p.status,
            "source": p.source,
            "surname": p.surname,
            "name": p.name,
            "gender": p.gender,
            "date_of_birth": p.date_of_birth,
            "religion": p.religion,
            "caste": p.caste,
            "current_address": p.current_address,
            "contact_phone": p.contact_phone,
            "photo_count": n,
            "has_login": p.user_id is not None,
            "created_at": p.created_at,
        }
        for p, n in rows
    ]
    return data, total


def _image_type(data: bytes) -> tuple[str, str] | None:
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
        db.add(
            ProfilePhoto(
                profile_id=p.id, storage_key=key, content_type=content_type, size_bytes=len(data), position=count + 1
            )
        )
        if not by_admin:
            _back_to_review(p, "photo added")
        db.commit()
    except Exception:
        db.rollback()
        storage.delete(key)
        raise
    log.success(
        "PROFILES",
        f"Photo {count + 1} of {MAX_PHOTOS} added to profile {p.profile_code} "
        f"({len(data) // 1024} KB, {content_type})",
    )
    return profile_dict(db, p)


def delete_photo(db: Session, p: CustomerProfile, photo_id: int) -> dict:
    photo = db.scalar(select(ProfilePhoto).where(ProfilePhoto.id == photo_id, ProfilePhoto.profile_id == p.id))
    if photo is None:
        raise not_found("Photo not found")
    key = photo.storage_key
    db.delete(photo)
    db.flush()
    for i, ph in enumerate(_photos(db, p.id), start=1):
        ph.position = i
    db.commit()
    storage.delete(key)
    log.info("PROFILES", f"Photo removed from profile {p.profile_code}")
    return profile_dict(db, p)


def _horoscope_type(data: bytes) -> tuple[str, str] | None:
    if data[:5] == b"%PDF-":
        return "application/pdf", "pdf"
    return _image_type(data)


def set_horoscope(db: Session, p: CustomerProfile, data: bytes) -> dict:
    if not data:
        raise bad_request("The file is empty")
    if len(data) > MAX_PHOTO_BYTES:
        raise bad_request("The file must be smaller than 5 MB")
    kind = _horoscope_type(data)
    if kind is None:
        raise bad_request("Upload a photo (JPEG, PNG, WEBP) or a PDF of the horoscope")
    content_type, ext = kind
    key = f"profiles/{p.id}/horoscope-{secrets.token_hex(8)}.{ext}"
    storage.save(key, data)
    old, p.horoscope_key, p.horoscope_type = p.horoscope_key, key, content_type
    db.commit()
    if old:
        storage.delete(old)
    log.info("PROFILES", f"Horoscope uploaded for profile {p.profile_code} ({content_type})")
    return profile_dict(db, p)


def remove_horoscope(db: Session, p: CustomerProfile) -> dict:
    old, p.horoscope_key, p.horoscope_type = p.horoscope_key, None, None
    db.commit()
    if old:
        storage.delete(old)
    return profile_dict(db, p)


def read_horoscope(db: Session, viewer_id: int, viewer_role: str, profile_id: int) -> tuple[bytes, str]:
    from app.modules.matching.service import horoscope_visible

    p = get_profile(db, profile_id)
    if not horoscope_visible(db, viewer_id, viewer_role, p):
        raise forbidden("You can't see this horoscope")
    data = storage.read(p.horoscope_key) if p.horoscope_key else None
    if data is None:
        raise not_found("No horoscope uploaded")
    return data, p.horoscope_type or "application/octet-stream"


def read_photo(db: Session, viewer_id: int, viewer_role: str, profile_id: int, photo_id: int) -> tuple[bytes, str]:
    """The photo's bytes, for its owner, Admins, and customers on the other side when the profile is live
    (the app blurs them when the owner asked for that). One query for the photo and both genders."""
    viewer_gender = (
        select(CustomerProfile.gender).where(CustomerProfile.user_id == viewer_id).limit(1).scalar_subquery()
    )
    row = db.execute(
        select(
            ProfilePhoto.storage_key,
            ProfilePhoto.content_type,
            CustomerProfile.user_id,
            CustomerProfile.status,
            CustomerProfile.gender,
            viewer_gender,
        )
        .join(CustomerProfile, CustomerProfile.id == ProfilePhoto.profile_id)
        .where(ProfilePhoto.id == photo_id, ProfilePhoto.profile_id == profile_id)
    ).first()
    if row is None:
        raise not_found("Photo not found")
    key, content_type, owner_id, status, gender, my_gender = row
    other_side = my_gender is not None and gender is not None and gender != my_gender
    visible = (
        viewer_role == "ADMIN"
        or owner_id == viewer_id
        or (viewer_role == "CUSTOMER" and status == "APPROVED" and other_side)
    )
    if not visible:
        raise forbidden("You can't see this photo")
    data = storage.read(key)
    if data is None:
        raise not_found("Photo not found")
    return data, content_type
