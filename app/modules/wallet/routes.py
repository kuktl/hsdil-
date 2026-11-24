"""The wallet URLs.

Mediator:  /api/v1/mediator/wallet...        (their own wallet only)
Admin:     /api/v1/admin/wallet...           (the company wallet)
           /api/v1/admin/wallets/...         (all mediator wallets together)
           /api/v1/admin/mediators/{id}/wallet...
           /api/v1/admin/withdrawals...

Money comes INTO a mediator wallet only by a deposit Admin records (cash/UPI received
outside the app) or, later, a Razorpay top-up. Claims move money from mediator to company.
"""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_role
from app.modules.wallet import service
from app.modules.wallet.schemas import (
    AttentionList, CompanyWalletResponse, CompanyWithdrawIn, DecideIn, DepositIn, MediatorWalletResponse,
    TransactionList, WalletOverviewResponse, WalletResponse, WithdrawalList, WithdrawalResponse, WithdrawIn,
)
from app.utils import Page, pagination

TypeFilter = Query(None, description="CREDIT (money in) or DEBIT (money out). Leave empty for both.")


def _page(data, total, page: Page) -> dict:
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


# ============================================================== Mediator
mediator_router = APIRouter(prefix="/mediator", tags=["Mediator: Wallet"])
mediator_only = require_role("MEDIATOR")


@mediator_router.get("/wallet", response_model=WalletResponse,
                     summary="My wallet: balance, what my coupons need, and what to do")
def my_wallet(me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return {"wallet": service.wallet_summary(db, me.id)}


@mediator_router.get("/wallet/transactions", response_model=TransactionList,
                     summary="My wallet statement, newest first")
def my_transactions(type: Literal["CREDIT", "DEBIT"] | None = TypeFilter, page: Page = Depends(pagination),
                    me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return _page(*service.list_transactions(db, me.id, type, page.limit, page.offset), page)


@mediator_router.post("/wallet/withdrawals", status_code=201, response_model=WithdrawalResponse,
                      summary="Ask to withdraw spare money (held until Admin pays or rejects it)",
                      responses={409: {"description": "More than the spare amount"}})
def request_withdrawal(data: WithdrawIn, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    w = service.request_withdrawal(db, me.id, data.amount, data.pay_to)
    return {"withdrawal": service.withdrawal_dict(db, w.id)}


@mediator_router.get("/wallet/withdrawals", response_model=WithdrawalList, summary="My withdrawals, newest first")
def my_withdrawals(page: Page = Depends(pagination), me: CurrentUser = Depends(mediator_only),
                   db: Session = Depends(get_db)):
    return _page(*service.list_withdrawals(db, status=None, mediator_id=me.id,
                                           limit=page.limit, offset=page.offset), page)


# ============================================================== Admin
admin_router = APIRouter(prefix="/admin", tags=["Admin: Wallets"])
admin_only = require_role("ADMIN")


@admin_router.get("/wallets/overview", response_model=WalletOverviewResponse,
                  summary="Money at a glance: company balance, deposits, who owes, pending withdrawals")
def overview(_: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"overview": service.admin_overview(db)}


@admin_router.get("/wallets/attention", response_model=AttentionList,
                  summary="Mediators who owe money or whose deposit doesn't cover their coupons")
def attention(page: Page = Depends(pagination), _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return _page(*service.attention_list(db, page.limit, page.offset), page)


@admin_router.post("/wallets/reminders", summary="Remind every mediator who is short or owes money")
def reminders(admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"reminded": service.send_reminders(db, admin.id)}


@admin_router.get("/wallet", response_model=CompanyWalletResponse, summary="The company wallet")
def company_wallet(_: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"wallet": service.company_summary(db)}


@admin_router.get("/wallet/transactions", response_model=TransactionList,
                  summary="The company wallet statement, newest first")
def company_transactions(type: Literal["CREDIT", "DEBIT"] | None = TypeFilter, page: Page = Depends(pagination),
                         _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return _page(*service.list_company_transactions(db, type, page.limit, page.offset), page)


@admin_router.post("/wallet/withdrawals", status_code=201, response_model=WithdrawalResponse,
                   summary="Take company earnings out to the bank (recorded as paid)",
                   responses={409: {"description": "More than the company balance"}})
def company_withdraw(data: CompanyWithdrawIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    w = service.company_withdrawal(db, admin.id, data.amount, data.pay_to, data.note)
    return {"withdrawal": service.withdrawal_dict(db, w.id)}


@admin_router.get("/mediators/{id}/wallet", response_model=MediatorWalletResponse,
                  summary="One mediator's wallet: balance, required deposit, owes")
def mediator_wallet(id: int, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    mediator = service.get_mediator(db, id)
    return {"mediator_id": mediator.id, "mediator_name": mediator.name, "wallet": service.wallet_summary(db, id)}


@admin_router.get("/mediators/{id}/wallet/transactions", response_model=TransactionList,
                  summary="One mediator's wallet statement, newest first")
def mediator_transactions(id: int, type: Literal["CREDIT", "DEBIT"] | None = TypeFilter,
                          page: Page = Depends(pagination), _: CurrentUser = Depends(admin_only),
                          db: Session = Depends(get_db)):
    service.get_mediator(db, id)
    return _page(*service.list_transactions(db, id, type, page.limit, page.offset), page)


@admin_router.post("/mediators/{id}/wallet/deposits", response_model=MediatorWalletResponse,
                   summary="Record money a mediator paid outside the app (cash, UPI, bank transfer)")
def record_deposit(id: int, data: DepositIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    mediator = service.get_mediator(db, id)
    wallet = service.record_deposit(db, admin.id, id, data.amount, data.note)
    return {"mediator_id": mediator.id, "mediator_name": mediator.name, "wallet": wallet}


@admin_router.get("/withdrawals", response_model=WithdrawalList, summary="All withdrawals, newest first")
def all_withdrawals(status: Literal["PENDING", "PAID", "REJECTED"] | None = Query(None),
                    mediator_id: int | None = Query(None, alias="mediatorId"),
                    page: Page = Depends(pagination), _: CurrentUser = Depends(admin_only),
                    db: Session = Depends(get_db)):
    return _page(*service.list_withdrawals(db, status=status, mediator_id=mediator_id,
                                           limit=page.limit, offset=page.offset), page)


@admin_router.post("/withdrawals/{id}/decision", response_model=WithdrawalResponse,
                   summary="Mark a mediator's withdrawal PAID (after paying) or REJECTED (money goes back)",
                   responses={409: {"description": "Already decided"}})
def decide(id: int, data: DecideIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    service.decide_withdrawal(db, admin.id, id, data.decision == "PAID", data.note)
    return {"withdrawal": service.withdrawal_dict(db, id)}
