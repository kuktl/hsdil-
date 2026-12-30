"""ID numbers a mediator types in, checked for the right shape before an admin looks at the card.

Only the last 4 digits of an Aadhaar number are kept (UIDAI rules: don't store full Aadhaar
numbers without need). PAN, Voter ID and driving licence numbers are kept in full so the admin
can match them against the card.
"""

import re

ID_TYPES = ("AADHAAR", "PAN", "VOTER_ID", "DRIVING_LICENCE")
NEEDS_BACK = {"AADHAAR", "VOTER_ID", "DRIVING_LICENCE"}  # PAN has nothing on the back

_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def _verhoeff_ok(number: str) -> bool:
    """Aadhaar's last digit is a Verhoeff check digit, so most typing mistakes are caught."""
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


_MESSAGES = {
    "AADHAAR": "Enter the 12-digit Aadhaar number as printed on the card",
    "PAN": "Enter the 10-character PAN, like ABCDE1234F",
    "VOTER_ID": "Enter the Voter ID (EPIC) number, like ABC1234567",
    "DRIVING_LICENCE": "Enter the driving licence number, like TS0920190012345",
}


def normalise(id_type: str, raw: str) -> str | None:
    """The number as we store it, or None if it isn't a valid number of that type."""
    value = re.sub(r"[\s\-/]", "", raw or "").upper()
    if id_type == "AADHAAR":
        if re.fullmatch(r"[2-9]\d{11}", value) and _verhoeff_ok(value):
            return f"XXXX XXXX {value[-4:]}"
        return None
    if id_type == "PAN":
        return value if re.fullmatch(r"[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]", value) else None
    if id_type == "VOTER_ID":
        return value if re.fullmatch(r"[A-Z]{3}\d{7}", value) else None
    if id_type == "DRIVING_LICENCE":
        # state (2 letters) + RTO (2 digits) + year (4) + number (7); older cards add a letter
        return value if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z]?\d{11}", value) else None
    return None


CARD_NAMES = {
    "AADHAAR": "Aadhaar card",
    "PAN": "PAN card",
    "VOTER_ID": "Voter ID card",
    "DRIVING_LICENCE": "driving licence",
}


def message(id_type: str) -> str:
    return _MESSAGES.get(id_type, "Enter a valid ID number")
