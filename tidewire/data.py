"""Synthetic test data. Every account, person, bank and merchant here is fictional.

The OTPs are fixed test codes so the demo and the offline test suite are deterministic.
They are shown in the demo UI on purpose: they unlock nothing outside this app.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Transfer:
    transfer_id: str
    kind: str  # "transfer" (money sent to a recipient) or "card" (card payment)
    amount: str
    recipient: str
    recipient_bank: str
    created: str
    status: str  # "processing" | "completed"
    eta: str = ""
    hold_reason: str = ""
    extra_days: str = ""
    completed_on: str = ""
    partner_reference: str = ""
    disputable: bool = False


@dataclass(frozen=True)
class Account:
    account_id: str
    holder: str
    first_name: str
    phone_last4: str
    test_otp: str
    transfers: tuple[Transfer, ...] = field(default_factory=tuple)


ACCOUNTS: dict[str, Account] = {
    "TW-100234": Account(
        account_id="TW-100234",
        holder="Jordan Avery",
        first_name="Jordan",
        phone_last4="0142",
        test_otp="246810",
        transfers=(
            Transfer(
                transfer_id="TR-5501",
                kind="transfer",
                amount="1,250 pounds",
                recipient="Maria Lopez",
                recipient_bank="Banco Marea",
                created="Thursday 27 November",
                status="processing",
                eta="Thursday 4 December",
                hold_reason="a routine compliance check",
                extra_days="one to two working days",
            ),
            Transfer(
                transfer_id="TR-5502",
                kind="transfer",
                amount="480 dollars",
                recipient="Dev Kumar",
                recipient_bank="Harbour Bank",
                created="Friday 28 November",
                status="completed",
                completed_on="Sunday 30 November",
                partner_reference="TWB-88412",
            ),
            Transfer(
                transfer_id="TR-5503",
                kind="card",
                amount="89.99 pounds",
                recipient="Kelpie Electronics",
                recipient_bank="",
                created="Monday 1 December",
                status="completed",
                completed_on="Monday 1 December",
                disputable=True,
            ),
        ),
    ),
    "TW-100587": Account(
        account_id="TW-100587",
        holder="Sam Rivera",
        first_name="Sam",
        phone_last4="7781",
        test_otp="135790",
        transfers=(
            Transfer(
                transfer_id="TR-7701",
                kind="transfer",
                amount="2,000 euros",
                recipient="Lee Chen",
                recipient_bank="Northshore Savings",
                created="Tuesday 25 November",
                status="processing",
                eta="Friday 5 December",
                hold_reason="a request for proof of payment",
                extra_days="two to three working days",
            ),
        ),
    ),
}


def find_transfer(transfer_id: str) -> tuple[Account, Transfer] | None:
    for account in ACCOUNTS.values():
        for transfer in account.transfers:
            if transfer.transfer_id == transfer_id:
                return account, transfer
    return None


def mask_account(account_id: str) -> str:
    """TW-100234 -> TW-••0234 (safe to show in logs and handoff summaries)."""
    if not account_id or len(account_id) < 4:
        return "unknown"
    return f"TW-••{account_id[-4:]}"
