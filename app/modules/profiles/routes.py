"""The profile URLs.

Customer:  /api/v1/me/profile...            their own profile
Admin:     /api/v1/admin/profiles...        every profile, Direct Upload, approve/reject
Both:      /api/v1/profiles/{id}/photos/{photoId}   a photo (owner or Admin only, for now)
"""

from typing import Literal

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_auth, require_role
from app.modules.profiles import service
from app.modules.profiles.schemas import (
    AcceptTermsIn, ProfileFields, ProfileList, ProfileResponse, ProfileStatus, StatusIn,
)
from app.utils import Page, pagination

PhotoFile = File(..., description="A JPEG, PNG or WEBP photo, smaller than 5 MB")


def _read_upload(file: UploadFile) -> bytes:
    return file.file.read(service.MAX_PHOTO_BYTES + 1)  # one byte more than allowed tells us it's too big


# ============================================================== Customer
customer_router = APIRouter(prefix="/me/profile", tags=["Customer: Profile"])
customer_only = require_role("CUSTOMER")


@customer_router.get("", response_model=ProfileResponse,
                     summary="My matrimony profile, with what's still missing before I can submit")
def my_profile(me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return {"profile": service.profile_dict(db, service.get_my_profile(db, me.id))}


@customer_router.patch("", response_model=ProfileResponse,
                       summary="Save some or all profile fields (part-filled is fine)")
def update_my_profile(data: ProfileFields, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    p = service.get_my_profile(db, me.id, lock=True)
    return {"profile": service.update_profile(db, p, data.model_dump(exclude_unset=True), by_admin=False)}


@customer_router.post("/accept-terms", response_model=ProfileResponse,
                      summary='Accept the Terms ("You are coming into this site completely on your wish")')
def accept_terms(data: AcceptTermsIn, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return {"profile": service.accept_terms(db, service.get_my_profile(db, me.id, lock=True), data.version)}


@customer_router.post("/submit", response_model=ProfileResponse,
                      summary="Send my profile to Haldi for approval (needs every required field, a photo, Terms)",
                      responses={400: {"description": "Lists the fields still missing"}})
def submit(me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return {"profile": service.submit(db, service.get_my_profile(db, me.id, lock=True))}


@customer_router.post("/photos", status_code=201, response_model=ProfileResponse,
                      summary="Add a photo (max 5, each under 5 MB)")
def add_my_photo(file: UploadFile = PhotoFile, me: CurrentUser = Depends(customer_only),
                 db: Session = Depends(get_db)):
    p = service.get_my_profile(db, me.id, lock=True)
    return {"profile": service.add_photo(db, p, _read_upload(file), by_admin=False)}


@customer_router.delete("/photos/{photo_id}", response_model=ProfileResponse, summary="Remove one of my photos")
def delete_my_photo(photo_id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return {"profile": service.delete_photo(db, service.get_my_profile(db, me.id, lock=True), photo_id)}


# ============================================================== Photos (owner or Admin)
photo_router = APIRouter(prefix="/profiles", tags=["Customer: Profile"])


@photo_router.get("/{profile_id}/photos/{photo_id}", response_class=Response,
                  summary="A profile photo (only its owner and Admins can see it, for now)",
                  responses={200: {"content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}}}})
def photo(profile_id: int, photo_id: int, me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    data, content_type = service.read_photo(db, me.id, me.role, profile_id, photo_id)
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, max-age=3600"})


# ============================================================== Admin
admin_router = APIRouter(prefix="/admin/profiles", tags=["Admin: Profiles"])
admin_only = require_role("ADMIN")


@admin_router.post("", status_code=201, response_model=ProfileResponse,
                   summary="Direct Upload: create a complete profile (approved at once), then add photos")
def create(data: ProfileFields, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"profile": service.admin_create(db, admin.id, data.model_dump(exclude_unset=True))}


@admin_router.get("", response_model=ProfileList, summary="Search profiles (name, surname, code, phone or caste)")
def search(status: ProfileStatus | None = Query(None),
           q: str | None = Query(None, max_length=100, description="Name, surname, profile code, phone or caste"),
           gender: Literal["MALE", "FEMALE"] | None = Query(None),
           religion: Literal["HINDU", "CHRISTIAN", "OTHERS"] | None = Query(None),
           source: Literal["APP", "ADMIN", "IMPORT"] | None = Query(None),
           page: Page = Depends(pagination), _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    data, total = service.list_profiles(db, status=status, q=q, gender=gender, religion=religion, source=source,
                                        limit=page.limit, offset=page.offset)
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


@admin_router.get("/{id}", response_model=ProfileResponse, summary="One profile, every field")
def one(id: int, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"profile": service.profile_dict(db, service.get_profile(db, id))}


@admin_router.patch("/{id}", response_model=ProfileResponse, summary="Edit any profile's fields")
def edit(id: int, data: ProfileFields, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = service.get_profile(db, id, lock=True)
    return {"profile": service.update_profile(db, p, data.model_dump(exclude_unset=True), by_admin=True)}


@admin_router.post("/{id}/status", response_model=ProfileResponse,
                   summary="Approve, reject (with a reason) or hide a profile")
def set_status(id: int, data: StatusIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"profile": service.set_status(db, admin.id, service.get_profile(db, id, lock=True), data.status, data.note)}


@admin_router.post("/{id}/photos", status_code=201, response_model=ProfileResponse,
                   summary="Add a photo to any profile (max 5, each under 5 MB)")
def add_photo(id: int, file: UploadFile = PhotoFile, _: CurrentUser = Depends(admin_only),
              db: Session = Depends(get_db)):
    return {"profile": service.add_photo(db, service.get_profile(db, id, lock=True), _read_upload(file), by_admin=True)}


@admin_router.delete("/{id}/photos/{photo_id}", response_model=ProfileResponse, summary="Remove a photo")
def delete_photo(id: int, photo_id: int, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"profile": service.delete_photo(db, service.get_profile(db, id, lock=True), photo_id)}
