import re
import threading
import time
from collections import defaultdict, deque
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_role
from app.errors import too_many
from app.modules.coupons import service
from app.modules.coupons.schemas import (
    AssignIn,
    AssignOut,
    BatchList,
    BatchResponse,
    ClaimedList,
    ClaimIn,
    ClaimOut,
    CouponList,
    CouponResponse,
    CreateBatchIn,
    CustomerList,
    DispatchIn,
    DispatchOut,
    GenerateIn,
    GenerateOut,
    SummaryOut,
)
from app.utils import Page, pagination

STATUSES = Literal["CREATED", "ASSIGNED", "DISPATCHED", "DELIVERED", "CLAIMED"]

admin_router = APIRouter(prefix="/admin", tags=["Admin: Coupons"])
admin_only = require_role("ADMIN")


@admin_router.post("/batches", status_code=201, response_model=BatchResponse, summary="Create a coupon batch")
def create_batch(data: CreateBatchIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"batch": service.create_batch(db, data, admin.id)}


@admin_router.get("/batches", response_model=BatchList, summary="List batches")
def list_batches(page: Page = Depends(pagination), _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    data, total = service.list_batches(db, page.limit, page.offset)
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


@admin_router.get("/batches/{id}", response_model=BatchResponse, summary="Get a batch")
def get_batch(id: int, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"batch": service.get_batch(db, id)}


@admin_router.post(
    "/batches/{id}/generate",
    status_code=201,
    response_model=GenerateOut,
    summary="Generate cards in a batch",
)
def generate(id: int, data: GenerateIn, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"generated": data.count, "batch": service.generate_coupons(db, id, data.count)}


@admin_router.get(
    "/batches/{id}/print-file",
    response_class=Response,
    summary="Download the print file (CSV with card numbers and codes)",
    responses={200: {"content": {"text/csv": {}}, "description": "CSV file"}},
)
def print_file(id: int, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    filename, content = service.print_file(db, admin.id, id)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@admin_router.post(
    "/batches/{id}/printed",
    response_model=BatchResponse,
    summary="Mark a batch as printed",
)
def printed(id: int, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"batch": service.mark_printed(db, admin.id, id)}


@admin_router.post(
    "/batches/{id}/assign",
    response_model=AssignOut,
    summary="Assign cards to a mediator",
)
def assign(id: int, data: AssignIn, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return service.assign_to_mediator(db, id, data.mediator_id, data.count, data.from_card, data.to_card)


@admin_router.get("/coupons", response_model=CouponList, summary="Search all coupons")
def list_coupons(
    status: STATUSES | None = Query(None),
    batch_id: int | None = Query(None, alias="batchId"),
    mediator_id: int | None = Query(None, alias="mediatorId"),
    code: str | None = Query(None, description="Part of a secret code, e.g. 7KQ"),
    card: str | None = Query(None, description="A card number, e.g. B12-00047"),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    clean_code = re.sub(r"[^A-Z0-9-]", "", (code or "").upper()) or None
    data, total = service.list_coupons(
        db,
        status=status,
        batch_id=batch_id,
        mediator_id=mediator_id,
        code=clean_code,
        card=card,
        limit=page.limit,
        offset=page.offset,
    )
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


mediator_router = APIRouter(prefix="/mediator", tags=["Mediator"])
mediator_only = require_role("MEDIATOR")


@mediator_router.get("/coupons/summary", response_model=SummaryOut, summary="Card counts by status")
def summary(me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return {"summary": service.mediator_summary(db, me.id)}


@mediator_router.get(
    "/coupons",
    response_model=CouponList,
    summary="List my cards (codes are never returned)",
)
def my_coupons(
    status: str | None = Query(
        None,
        description="AVAILABLE, ASSIGNED, DISPATCHED, DELIVERED or CLAIMED",
        pattern="(?i)^(AVAILABLE|ASSIGNED|DISPATCHED|DELIVERED|CLAIMED)$",
    ),
    card: str | None = Query(None, description="Look up one card number, e.g. B12-00047"),
    page: Page = Depends(pagination),
    me: CurrentUser = Depends(mediator_only),
    db: Session = Depends(get_db),
):
    data, total = service.list_mediator_coupons(
        db, me.id, status.upper() if status else None, page.limit, page.offset, card
    )
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


@mediator_router.post(
    "/cards/{card_no}/dispatch",
    response_model=DispatchOut,
    summary="Dispatch a card to a customer (idempotent)",
    responses={409: {"description": "Already sent to someone else, or not in hand"}},
)
def dispatch(card_no: str, data: DispatchIn, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.dispatch_coupon(db, me.id, card_no, data.customer_name, data.customer_phone, data.address)


@mediator_router.post(
    "/cards/{card_no}/delivered",
    response_model=CouponResponse,
    summary="Mark a card as delivered",
    responses={409: {"description": "Not dispatched yet"}},
)
def delivered(card_no: str, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.mark_delivered(db, me.id, card_no)


@mediator_router.get("/customers", response_model=CustomerList, summary="List my customers")
def my_customers(
    page: Page = Depends(pagination), me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)
):
    data, total = service.mediator_customers(db, me.id, page.limit, page.offset)
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


customer_router = APIRouter(prefix="/customer", tags=["Customer: Scratch cards"])
customer_only = require_role("CUSTOMER")

# Per-customer limit on claim attempts, against code guessing.
_CLAIM_WINDOW, _CLAIM_LIMIT = 15 * 60, 10
_claims: dict[int, deque[float]] = defaultdict(deque)
_claims_lock = threading.Lock()


def claim_rate_limit(me: CurrentUser = Depends(customer_only)) -> CurrentUser:
    now = time.monotonic()
    with _claims_lock:
        recent = _claims[me.id]
        while recent and recent[0] < now - _CLAIM_WINDOW:
            recent.popleft()
        if len(recent) >= _CLAIM_LIMIT:
            raise too_many("Too many tries. Please wait a few minutes and check the code on your card.")
        recent.append(now)
    return me


@customer_router.post(
    "/coupons/claim",
    response_model=ClaimOut,
    summary="Claim a delivered card by its code",
    responses={
        404: {"description": "No such code"},
        409: {"description": "Already used, or not delivered yet"},
        429: {"description": "Too many tries"},
    },
)
def claim(data: ClaimIn, me: CurrentUser = Depends(claim_rate_limit), db: Session = Depends(get_db)):
    return service.claim_coupon(db, me.id, data.code)


@customer_router.get("/coupons", response_model=ClaimedList, summary="List my claimed cards")
def my_claimed(
    page: Page = Depends(pagination), me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)
):
    data, total = service.customer_coupons(db, me.id, page.limit, page.offset)
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}
