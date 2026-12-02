"""PII / PCI redaction applied to every transcript line and audit detail before storage.

Raw caller speech lives only in memory for the duration of the call (the agent needs the
account number and code to verify). What is persisted, exported or shown as "stored" is
the output of ``redact``.

Covered: card numbers (Luhn-checked PAN, 13 to 19 digits), CVV/security codes, IBANs,
sort codes, bank account numbers, SSN-style national IDs, email addresses, phone numbers,
one-time passcodes and Tidewire account numbers (masked to the last four digits).
Not covered: personal names and free-text addresses (see docs/system-card.md).
"""

from __future__ import annotations

import re

from tidewire.nlu import collapse_spoken_digits

TAGS = ("CARD", "CVV", "IBAN", "SORT_CODE", "BANK_ACCOUNT", "NATIONAL_ID", "EMAIL", "PHONE",
        "OTP", "ACCOUNT")


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_CVV_RE = re.compile(r"\b(cvv|cvc|security code|card code)\b(\D{0,15})(\d{3,4})\b", re.I)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b", re.I)
_SORT_RE = re.compile(r"(?<![\d-])\d{2}-\d{2}-\d{2}(?![\d-])")
_SSN_RE = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE_RE = re.compile(r"(?<![\w-])\+?\d[\d ()-]{8,}\d(?![\w-])")
_ACCOUNT_RE = re.compile(r"\bT\s*W[\s-]*(\d{2})(\d{4})\b", re.I)
_BANK_ACCOUNT_RE = re.compile(r"\b(account (?:number|no\.?)|acct)\b(\D{0,12})(\d{8,12})\b", re.I)
_OTP_RE = re.compile(r"(?<![\d-])\d{6}(?![\d-])")


def redact(text: str, *, spoken: bool = True) -> tuple[str, dict[str, int]]:
    """Return (redacted_text, counts_by_tag). ``spoken`` collapses spoken digits first."""
    counts: dict[str, int] = {}

    def bump(tag: str) -> None:
        counts[tag] = counts.get(tag, 0) + 1

    def card(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            bump("CARD")
            return "[CARD]"
        return m.group(0)

    def cvv(m: re.Match) -> str:
        bump("CVV")
        return f"{m.group(1)}{m.group(2)}[CVV]"

    def account(m: re.Match) -> str:
        bump("ACCOUNT")
        return f"TW-••{m.group(2)}"

    def bank_account(m: re.Match) -> str:
        bump("BANK_ACCOUNT")
        return f"{m.group(1)}{m.group(2)}[BANK_ACCOUNT]"

    def simple(tag: str):
        def _sub(m: re.Match) -> str:
            bump(tag)
            return f"[{tag}]"
        return _sub

    # Patterns whose separators matter run before spoken digits are collapsed.
    text = _EMAIL_RE.sub(simple("EMAIL"), text)
    text = _SSN_RE.sub(simple("NATIONAL_ID"), text)
    text = _SORT_RE.sub(simple("SORT_CODE"), text)
    if spoken:
        text = collapse_spoken_digits(text)
    text = _CVV_RE.sub(cvv, text)
    text = _CARD_RE.sub(card, text)
    text = _IBAN_RE.sub(lambda m: (bump("IBAN") or "[IBAN]") if re.search(r"\d{4}", m.group(0))
                        and re.match(r"[A-Z]{2}\d{2}", m.group(0), re.I) and len(
                            re.sub(r"\s", "", m.group(0))) >= 15 else m.group(0), text)
    text = _ACCOUNT_RE.sub(account, text)
    text = _BANK_ACCOUNT_RE.sub(bank_account, text)
    text = _PHONE_RE.sub(lambda m: (bump("PHONE") or "[PHONE]")
                         if len(re.sub(r"\D", "", m.group(0))) >= 10 else m.group(0), text)
    text = _OTP_RE.sub(simple("OTP"), text)
    return text, counts


def find_leaks(text: str) -> list[str]:
    """Return tags of anything sensitive still present (used by QA and tests)."""
    _, counts = redact(text)
    return sorted(counts)
