from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from app.modules.common import CamelModel
from app.modules.coupons.schemas import Money

Text = Annotated[str, Field(min_length=2, max_length=150)]


class WalletSummary(CamelModel):
    balance: Decimal  # negative when the mediator owes the company
    coupons_held: int  # unclaimed, unexpired
    required_deposit: Decimal  # total value of coupons_held
    shortfall: Decimal
    spare: Decimal  # withdrawable amount
    owes: Decimal
    can_receive_coupons: bool
    message: str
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


class CompanyWallet(CamelModel):
    balance: Decimal
    total_credited: Decimal
    total_debited: Decimal
    transactions: int
    last_activity_at: datetime | None


class CompanyWalletResponse(CamelModel):
    wallet: CompanyWallet


class TransactionRow(CamelModel):
    id: int
    type: str  # CREDIT or DEBIT
    amount: Decimal
    balance_after: Decimal
    reference: str  # e.g. claim:45, withdrawal:7
    note: str | None
    created_at: datetime


class TransactionList(CamelModel):
    data: list[TransactionRow]
    page: int
    limit: int
    total: int


class WalletOverview(CamelModel):
    company_balance: Decimal
    mediator_wallets: int
    mediator_deposits_held: Decimal  # sum of mediator balances
    mediators_owing: int
    total_owed: Decimal
    mediators_short: int  # deposit below required, but not owing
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


class DepositIn(CamelModel):
    amount: Money
    note: Text  # e.g. "Cash received at office"

    model_config = {"json_schema_extra": {"example": {"amount": 5000, "note": "Cash received at office"}}}


class WithdrawIn(CamelModel):
    amount: Money
    pay_to: Text  # UPI id or bank details

    model_config = {"json_schema_extra": {"example": {"amount": 1000, "payTo": "ravi@upi"}}}


class CompanyWithdrawIn(WithdrawIn):
    note: str | None = Field(None, max_length=255)

    model_config = {
        "json_schema_extra": {
            "example": {"amount": 1000, "payTo": "Haldi HDFC current account", "note": "Monthly transfer"}
        }
    }


class DecideIn(CamelModel):
    decision: Literal["PAID", "REJECTED"]
    note: Text  # UTR when paid, reason when rejected

    model_config = {"json_schema_extra": {"example": {"decision": "PAID", "note": "UPI ref 412345678901"}}}


class WithdrawalRow(CamelModel):
    id: int
    wallet: str  # MEDIATOR or COMPANY
    mediator_id: int | None
    mediator_name: str | None
    amount: Decimal
    status: str  # PENDING, PAID, REJECTED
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
