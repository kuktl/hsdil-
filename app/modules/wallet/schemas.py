"""Requests and answers for wallets. Money is sent as a string with 2 decimals ("500.00")."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from app.modules.common import CamelModel
from app.modules.coupons.schemas import Money

Text = Annotated[str, Field(min_length=2, max_length=150)]


# ------------------------------------------------------------ Mediator wallet
class WalletSummary(CamelModel):
    balance: Decimal                 # below 0 = the mediator owes the company
    coupons_held: int                # unclaimed, unexpired coupons in hand
    required_deposit: Decimal        # their total value: what the balance should cover
    shortfall: Decimal               # how much to add to cover them (0 if covered)
    spare: Decimal                   # how much could be withdrawn (0 if none)
    owes: Decimal                    # how much is owed to the company (0 if balance >= 0)
    can_receive_coupons: bool        # false while the mediator owes
    message: str                     # one sentence the app can show as-is
    total_credited: Decimal
    total_debited: Decimal
    transactions: int
    last_activity_at: datetime | None


class WalletResponse(CamelModel):
    wallet: WalletSummary


class MediatorWalletResponse(CamelModel):
    mediator_id: int
    mediator_name: str
    wallet: WalletSummary


# ------------------------------------------------------------ Company wallet
class CompanyWallet(CamelModel):
    balance: Decimal
    total_credited: Decimal          # all money in (claims)
    total_debited: Decimal           # all money out (withdrawals)
    transactions: int
    last_activity_at: datetime | None


class CompanyWalletResponse(CamelModel):
    wallet: CompanyWallet


# ------------------------------------------------------------ Statements
class TransactionRow(CamelModel):
    id: int
    type: str                        # CREDIT (money in) or DEBIT (money out)
    amount: Decimal
    balance_after: Decimal
    reference: str                   # what caused it: claim:45, deposit:…, withdrawal:7
    note: str | None
    created_at: datetime


class TransactionList(CamelModel):
    data: list[TransactionRow]
    page: int
    limit: int
    total: int


# ------------------------------------------------------------ Admin dashboard
class WalletOverview(CamelModel):
    company_balance: Decimal
    mediator_wallets: int
    mediator_deposits_held: Decimal  # all mediator balances added up
    mediators_owing: int
    total_owed: Decimal
    mediators_short: int             # deposit doesn't cover their coupons (but not owing)
    pending_withdrawals: int
    pending_withdrawals_amount: Decimal


class WalletOverviewResponse(CamelModel):
    overview: WalletOverview


class AttentionRow(CamelModel):
    mediator_id: int
    name: str
    phone: str
    balance: Decimal
    coupons_held: int
    required_deposit: Decimal
    shortfall: Decimal
    owes: Decimal


class AttentionList(CamelModel):
    data: list[AttentionRow]
    page: int
    limit: int
    total: int


# ------------------------------------------------------------ Deposits and withdrawals
class DepositIn(CamelModel):
    amount: Money
    note: Text                       # e.g. "Cash received at office", "UPI ref 4321…"

    model_config = {"json_schema_extra": {"example": {"amount": 5000, "note": "Cash received at office"}}}


class WithdrawIn(CamelModel):
    amount: Money
    pay_to: Text                     # UPI id or bank details

    model_config = {"json_schema_extra": {"example": {"amount": 1000, "payTo": "ravi@upi"}}}


class CompanyWithdrawIn(WithdrawIn):
    note: str | None = Field(None, max_length=255)

    model_config = {"json_schema_extra": {"example": {"amount": 1000, "payTo": "Haldi HDFC current account",
                                                      "note": "Monthly transfer"}}}


class DecideIn(CamelModel):
    decision: Literal["PAID", "REJECTED"]
    note: Text                       # payment reference (UTR) when paid, or the reason when rejected

    model_config = {"json_schema_extra": {"example": {"decision": "PAID", "note": "UPI ref 412345678901"}}}


class WithdrawalRow(CamelModel):
    id: int
    wallet: str                      # MEDIATOR or COMPANY
    mediator_id: int | None
    mediator_name: str | None
    amount: Decimal
    status: str                      # PENDING, PAID, REJECTED
    pay_to: str
    decision_note: str | None
    decided_at: datetime | None
    created_at: datetime


class WithdrawalResponse(CamelModel):
    withdrawal: WithdrawalRow


class WithdrawalList(CamelModel):
    data: list[WithdrawalRow]
    page: int
    limit: int
    total: int
