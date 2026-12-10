"""Karigar labour rates per item type.

Each karigar can charge a different making rate for each item type (for example
Rings 350/g, Chains 250/g). The list is kept on the party as
``extra["labourRates"] = [{"category": "Rings", "ratePerGram": 350}, ...]``.
An item type with no rate of its own uses the party's default making rate.
"""


def _num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def clean_labour_rates(rows):
    """Check and tidy the list sent from the party form.

    Returns (rows, error). Blank rows are dropped; a rate can't be negative and
    an item type can appear only once.
    """
    if rows in (None, ""):
        return [], None
    if not isinstance(rows, list):
        return None, "Labour rates must be a list of item types and rates."
    cleaned, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        category = str(row.get("category") or "").strip()
        raw_rate = row.get("ratePerGram")
        if not category or raw_rate in (None, ""):
            continue
        try:
            rate = float(raw_rate)
        except (TypeError, ValueError):
            return None, f"Labour rate for {category} must be a number."
        if rate < 0:
            return None, f"Labour rate for {category} can't be negative."
        key = category.lower()
        if key in seen:
            return None, f"{category} is listed twice in the labour rates."
        seen.add(key)
        cleaned.append({"category": category, "ratePerGram": round(rate, 2)})
    return cleaned, None


def labour_rate_for(party, category=None):
    """The making rate (per gram) this karigar charges for an item type.

    Uses the item type's own rate when one is saved, else the party's default rate.
    """
    if party is None:
        return 0.0
    wanted = str(category or "").strip().lower()
    if wanted:
        for row in (party.extra or {}).get("labourRates") or []:
            if isinstance(row, dict) and str(row.get("category") or "").strip().lower() == wanted:
                return _num(row.get("ratePerGram"))
    return _num(party.making_rate_per_gram)
