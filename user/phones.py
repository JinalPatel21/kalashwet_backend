"""Phone number normalisation for customer accounts (Indian mobiles)."""
import re

MOBILE_RE = re.compile(r"^[6-9]\d{9}$")


def normalize_mobile(value):
    """Return the 10-digit mobile number in `value`, or None if it isn't one.

    Accepts the usual ways people type it: +91 98765 43210, 098765-43210,
    919876543210, 9876543210.
    """
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if MOBILE_RE.match(digits) else None


def phone_lookup_values(value):
    """Values to match a stored phone against: as typed, and normalised."""
    raw = str(value or "").strip()
    normalized = normalize_mobile(raw)
    return [v for v in {raw, normalized} if v]
