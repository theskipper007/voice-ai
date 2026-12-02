"""Speech-friendly normalisation and extraction used by the scripted (fixture) agent.

Speech recognisers return things like "t w one zero zero two three four" or "TW 100234".
``normalize`` turns runs of spoken digits into numerals so the same regexes work for
typed and spoken input.
"""

from __future__ import annotations

import re

DIGIT_WORDS = {
    "zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "to": "2", "three": "3",
    "four": "4", "for": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9",
}
# "to", "for", "o" and "oh" are only treated as digits inside a run of other digits.
_AMBIGUOUS = {"to", "for", "o", "oh"}

ACCOUNT_RE = re.compile(r"\bt\s*\.?\s*w\s*\.?[\s-]*(\d[\d\s-]{4,8}\d)\b", re.I)
TRANSFER_RE = re.compile(r"\bt\s*\.?\s*r\s*\.?[\s-]*(\d{4})\b", re.I)
OTP_RE = re.compile(r"(?<![\d-])(\d{6})(?![\d-])")


def normalize(text: str, keep_case: bool = False) -> str:
    """Collapse spoken digit runs ("two four six") into "246"; lower-case unless keep_case."""
    text = text.replace("’", "'")
    if not keep_case:
        text = text.lower()
    tokens = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?|\d+|[^\sA-Za-z\d]", text)
    out: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if not run:
            return
        # "to" / "for" at the edge of a run are words ("sent it to two four six").
        lead: list[str] = []
        trail: list[str] = []
        while run and run[0].lower() in ("to", "for"):
            lead.append(run.pop(0))
        while run and run[-1].lower() in ("to", "for"):
            trail.insert(0, run.pop())
        out.extend(lead)
        if run:
            strong = any(t.lower() not in _AMBIGUOUS and not t.isdigit() for t in run)
            if len(run) >= 2 and (strong or all(t.isdigit() for t in run)):
                out.append("".join(DIGIT_WORDS.get(t.lower(), t) for t in run))
            else:
                out.extend(run)
        out.extend(trail)
        run.clear()

    for tok in tokens:
        if tok.lower() in DIGIT_WORDS or tok.isdigit():
            run.append(tok)
        else:
            flush()
            out.append(tok)
    flush()
    text = " ".join(out)
    text = re.sub(r"\s+([.,!?;:])", r"\1", text)
    text = re.sub(r"\s*-\s*", "-", text)
    return text


def extract_account(text: str) -> str | None:
    match = ACCOUNT_RE.search(normalize(collapse_spoken_digits(text)))
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(1))
    return f"TW-{digits}" if len(digits) == 6 else None


def extract_transfer(text: str) -> str | None:
    match = TRANSFER_RE.search(normalize(text))
    return f"TR-{match.group(1)}" if match else None


def extract_otp(text: str) -> str | None:
    norm = ACCOUNT_RE.sub(" ", normalize(collapse_spoken_digits(text)))
    norm = re.sub(r"(?<=\d)\s+(?=\d)", "", norm)  # "246 810" -> "246810"
    match = OTP_RE.search(norm)
    return match.group(1) if match else None


def _has(text: str, *phrases: str) -> bool:
    return any(p in text for p in phrases)


def classify(text: str) -> str:
    """Return one of the supported intents, or "out_of_scope".

    Intents: not_received, delayed, dispute, human, goodbye, affirm, deny, greeting,
    identity (the caller is only giving an account number or code), out_of_scope.
    """
    t = normalize(text)
    if _has(t, "human", "real person", "a person", "an agent", "representative",
            "manager", "supervisor", "someone else", "operator", "speak to someone",
            "talk to someone"):
        return "human"
    if _has(t, "dispute", "didn't authori", "did not authori", "unauthori", "fraud",
            "don't recognise", "don't recognize", "charged twice", "double charged",
            "wrong amount", "chargeback", "not mine"):
        return "dispute"
    completed = _has(t, "complete", "completed", "says delivered", "says sent",
                     "marked as sent", "shows sent")
    missing = _has(t, "not received", "hasn't received", "haven't received",
                   "hasn't arrived", "not arrived", "hasn't got", "didn't get",
                   "never got", "not there", "hasn't come", "no money", "isn't there",
                   "hasn't shown", "not showing", "doesn't have")
    if completed and missing:
        return "not_received"
    if _has(t, "where is my money", "where's my money", "delayed", "delay", "late",
            "stuck", "taking long", "taking ages", "taking forever", "still processing",
            "transfer status", "status of", "track", "hasn't arrived", "not arrived",
            "waiting", "where is my transfer", "where's my transfer", "my transfer",
            "my money"):
        return "delayed"
    if extract_account(t) or extract_otp(t) or extract_transfer(t):
        return "identity"
    if re.fullmatch(r"(no|nope|no thanks?|no thank you|that's all|that is all|nothing else"
                    r"|i'm good|i'm fine|all good)[.!]?( thanks?| thank you)?[.!]?", t):
        return "deny"
    if _has(t, "bye", "goodbye", "that's everything", "hang up", "end the call"):
        return "goodbye"
    if re.match(r"(yes|yeah|yep|sure|ok|okay|please|go ahead|do that|yes please|that would"
                r"|sounds good|connect me)", t):
        return "affirm"
    if re.fullmatch(r"(hi|hello|hey|good (morning|afternoon|evening))[.!]?( there)?[.!]?", t):
        return "greeting"
    if re.fullmatch(r"(thanks|thank you|cheers|great|perfect|ok thanks)[.!]?", t):
        return "deny"
    return "out_of_scope"


FRUSTRATION_MARKERS = (
    "ridiculous", "unacceptable", "useless", "hurry", "right now", "immediately",
    "waiting forever", "a week", "fed up", "annoyed", "angry", "seriously", "joke",
    "come on", "!!", "just tell me",
)


def sentiment(caller_lines: list[str]) -> str:
    joined = " ".join(normalize(line) for line in caller_lines)
    hits = sum(joined.count(m) for m in FRUSTRATION_MARKERS)
    if hits >= 2:
        return "frustrated"
    if hits == 1:
        return "concerned"
    return "calm"


_DIGIT_TOKEN = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|\d+)"
_DIGIT_RUN_RE = re.compile(rf"\b{_DIGIT_TOKEN}(?:[\s,-]+{_DIGIT_TOKEN})+\b", re.I)


def collapse_spoken_digits(text: str) -> str:
    """In-place version of the digit collapsing in ``normalize``: everything that is not a
    digit run (case, punctuation, emails) is left exactly as it was. Used by redaction."""

    def sub(m: re.Match) -> str:
        toks = re.split(r"[\s,-]+", m.group(0))
        spoken = any(t.lower() in DIGIT_WORDS and t.lower() not in _AMBIGUOUS for t in toks)
        digits_only = all(t.isdigit() for t in toks)
        total = sum(len(t) if t.isdigit() else 1 for t in toks)
        if spoken or (digits_only and max(len(t) for t in toks) <= 4 and 6 <= total <= 19):
            return "".join(DIGIT_WORDS.get(t.lower(), t) for t in toks)
        return m.group(0)

    return _DIGIT_RUN_RE.sub(sub, text)
