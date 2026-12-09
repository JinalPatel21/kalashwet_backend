"""Gold and silver.

Every purity in the masters (settings metal.purities) belongs to one metal:
{"key": "925", "label": "925 Sterling Silver", "metal": "SILVER", "factor": 0.925}.
A purity saved without "metal" is gold, so everything that existed before
silver keeps working exactly as it did.

Rates: gold keeps its own per-karat rates (gold24k, gold22k, ...). Silver has
one fine (999) rate per gram (rates "silver"); a silver purity's rate is that
rate x its factor, unless a rate was typed for it by hand (rates
"silverRates": {"925": 150}).
"""
import re
from decimal import ROUND_HALF_UP, Decimal

GOLD = "GOLD"
SILVER = "SILVER"
METALS = (GOLD, SILVER)


def norm_metal(value, default=GOLD):
    text = str(value or "").strip().upper()
    if text.startswith("SILVER") or text in ("AG", "SLV"):
        return SILVER
    if text.startswith("GOLD") or text == "AU":
        return GOLD
    return default


def _purities(settings_data=None):
    if settings_data is None:
        from core.services.settings import get_settings_data

        settings_data = get_settings_data() or {}
    return [p for p in ((settings_data.get("metal") or {}).get("purities") or []) if isinstance(p, dict)]


def ornament_purity_percent(metal, settings_data=None):
    """Usual purity % of old ornaments of a metal, from the purity masters.

    The purest master below fine metal (e.g. 22K for gold, 925 for silver).
    """
    rows = []
    saved = [e for e in _purities(settings_data) if norm_metal(e.get("metal")) == norm_metal(metal)]
    if not saved:  # no masters saved for this metal: use the starting masters
        from core.services.settings import DEFAULT_METAL_PURITIES
        saved = DEFAULT_METAL_PURITIES
    for entry in saved:
        if norm_metal(entry.get("metal")) != norm_metal(metal):
            continue
        try:
            pct = float(entry.get("purityPercentage") or float(entry.get("factor") or 0) * 100)
        except (TypeError, ValueError):
            continue
        if pct > 0:
            rows.append(pct)
    below_fine = [p for p in rows if p < 99]
    return max(below_fine or rows or [0.0])


def purity_entry(key, settings_data=None):
    wanted = str(key or "").strip().upper()
    if not wanted:
        return None
    for entry in _purities(settings_data):
        if str(entry.get("key") or "").strip().upper() == wanted:
            return entry
    return None


def metal_of_purity(key, settings_data=None):
    """GOLD or SILVER for a purity key ('18K' -> GOLD, '925' -> SILVER)."""
    entry = purity_entry(key, settings_data)
    if entry and entry.get("metal"):
        return norm_metal(entry.get("metal"))
    text = str(key or "").strip().upper()
    if "SILVER" in text or (entry and "SILVER" in str(entry.get("label") or "").upper()):
        return SILVER
    return GOLD


def purity_factor(key, settings_data=None):
    """Fine-metal share of a purity (0.925 for 925), from the masters."""
    entry = purity_entry(key, settings_data) or {}
    try:
        factor = float(entry.get("factor") or 0) or float(entry.get("purityPercentage") or 0) / 100
    except (TypeError, ValueError):
        factor = 0.0
    if factor <= 0:
        digits = re.match(r"^(\d{3})$", str(key or "").strip())  # '925' -> 0.925
        factor = int(digits.group(1)) / 1000 if digits else 0.0
    return factor


def silver_purity_rates(rates, settings_data=None):
    """Rate per gram for every silver purity in the masters."""
    fine = float((rates or {}).get("silver") or 0)
    manual = (rates or {}).get("silverRates") or {}
    result = {}
    for entry in _purities(settings_data):
        key = str(entry.get("key") or "").strip().upper()
        if not key or metal_of_purity(key, settings_data) != SILVER:
            continue
        typed = manual.get(key) if isinstance(manual, dict) else None
        try:
            typed = float(typed) if typed not in (None, "") else 0.0
        except (TypeError, ValueError):
            typed = 0.0
        factor = purity_factor(key, settings_data)
        if typed > 0:
            result[key] = round(typed, 2)
        elif fine > 0 and factor > 0:
            # 999 is the fine rate itself; others are a share of it.
            result[key] = round(fine if factor >= 0.999 else fine * factor, 2)
    return result


def silver_rate(key, rates=None, settings_data=None):
    if rates is None:
        from core.services.rates import get_rates_dict

        rates = get_rates_dict()
    return float(silver_purity_rates(rates, settings_data).get(str(key or "").strip().upper()) or 0)


def money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def market_discount_extra(weight, bill_rate, market_rate):
    """Market value vs what the supplier billed, for a bar bought below market.

    1000 g at market Rs 150/g = 1,50,000; billed Rs 97.09/g = 97,090
    -> discount 52,910 (35.27%). Empty when no market rate was given.
    """
    try:
        weight = float(weight or 0)
        bill_rate = float(bill_rate or 0)
        market_rate = float(market_rate or 0)
    except (TypeError, ValueError):
        return {}
    if market_rate <= 0 or weight <= 0:
        return {}
    market_value = round(weight * market_rate, 2)
    bill_value = round(weight * bill_rate, 2)
    discount = round(market_value - bill_value, 2)
    return {
        "marketRatePerGram": round(market_rate, 2),
        "marketValue": market_value,
        "billValue": bill_value,
        "discountAmount": discount,
        "discountPercent": round(discount * 100 / market_value, 2) if market_value else 0,
    }
