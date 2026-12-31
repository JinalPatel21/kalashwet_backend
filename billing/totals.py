"""Server-side invoice totals.

The ERP billing desk sends line items, other charges and the GST rate but
never the invoice totals, so the server must compute them; trusting (or
defaulting) client totals is how invoices ended up stored at Rs.0.

The arithmetic mirrors the desk's on-screen calculation
(BillingInvoices.jsx `formTotals`) so the stored invoice matches what staff
saw when they saved it:

    gold    = net_weight * gold_rate          (to the paisa)
    diamond = carats * diamond_rate           (to the paisa)
    making  = making_charges, else by makingType: per gram (net * making_rate),
              per piece (pieces * makingValue) or % of metal (gold * makingValue / 100)
    taxable = sum(gold + diamond + making) + other charges
    gst     = taxable * rate / 100            (to the paisa; 0 for a non-GST memo without GST)
    total   = taxable + gst
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

COMPONENT_KEYS = (
    "netWeightGrams", "goldRatePerGram", "diamondCarats", "diamondRatePerCarat",
    "makingCharges", "makingRatePerGram",
)
DEFAULT_GST_RATE = Decimal("3")
DEFAULT_HOME_STATE_CODE = "24"  # Gujarat; overridden by settings company.stateCode


def dec(value, default="0"):
    try:
        if value is None or value == "":
            return Decimal(default)
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)
    return number if number.is_finite() else Decimal(default)


def rupees(value):
    """Whole rupees, half up (JavaScript Math.round for positive amounts)."""
    return Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def paise(value):
    """Money to the paisa, half up: 0.265 ct x 6,500 = 1,722.50 (the screen's toPaise)."""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _has(item, key):
    return item.get(key) not in (None, "")


def item_total(item):
    """Line total for one item, from its components when it has any."""
    if not isinstance(item, dict):
        return Decimal("0")
    if not any(_has(item, key) for key in COMPONENT_KEYS):
        return dec(item.get("totalAmount", item.get("amount")))
    net = dec(item.get("netWeightGrams"))
    gold = paise(net * dec(item.get("goldRatePerGram")))
    breakdown = item.get("diamondBreakdown")
    if isinstance(breakdown, list) and len(breakdown) > 0:
        diamond = Decimal("0")
        for row in breakdown:
            if not isinstance(row, dict):
                continue
            r_wt = dec(row.get("carats") or row.get("wt") or row.get("weightCts"))
            r_rate = dec(row.get("rate") if row.get("rate") not in (None, "") else (row.get("ratePerCarat") if row.get("ratePerCarat") not in (None, "") else item.get("diamondRatePerCarat")))
            diamond += paise(r_wt * r_rate)
    else:
        diamond = paise(dec(item.get("diamondCarats")) * dec(item.get("diamondRatePerCarat")))
    making_type = str(item.get("makingType") or "PER_GRAM").upper()
    if _has(item, "makingCharges"):
        making = dec(item.get("makingCharges"))
    elif making_type == "PER_PIECE":
        making = paise(max(Decimal("1"), dec(item.get("makingPieces"), "1")) * dec(item.get("makingValue")))
    elif making_type == "PERCENT":
        making = paise(gold * dec(item.get("makingValue")) / 100)
    else:
        from core.metals import metal_of_purity
        is_silver = metal_of_purity(item.get("goldPurity")) == "SILVER"
        gross = dec(item.get("grossWeightGrams"))
        labour_wt = gross if (is_silver and gross > 0) else net
        making = paise(labour_wt * dec(item.get("makingRatePerGram")))
    return gold + diamond + making


def is_zero_tax(data):
    invoice_type = str(data.get("invoiceType") or "").upper()
    apply_gst = data.get("applyGst")
    return invoice_type == "NON_GST_MEMO" and apply_gst in (False, "false", "False", 0, "0")


def is_inter_state(data, home_state_code=DEFAULT_HOME_STATE_CODE):
    if str(data.get("supplyType") or "").upper() == "INTER_STATE":
        return True
    place = str(data.get("placeOfSupply") or "").strip()
    return bool(place) and not place.startswith(str(home_state_code or DEFAULT_HOME_STATE_CODE))


def gst_split(gst_amount, inter_state):
    gst_amount = Decimal(gst_amount)
    if inter_state:
        return Decimal("0"), Decimal("0"), gst_amount
    cgst = paise(gst_amount / 2)
    return cgst, gst_amount - cgst, Decimal("0")


def compute_from_items(data, gst_rate, home_state_code=DEFAULT_HOME_STATE_CODE):
    """Totals for an invoice built from line items + other charges."""
    items = [item for item in (data.get("items") or []) if isinstance(item, dict)]
    line_totals = [item_total(item) for item in items]
    items_subtotal = sum(line_totals, Decimal("0"))
    other = sum((dec((charge or {}).get("amount")) for charge in (data.get("otherCharges") or []) if isinstance(charge, dict)), Decimal("0"))
    taxable = items_subtotal + other
    zero_tax = is_zero_tax(data)
    rate = Decimal("0") if zero_tax else dec(gst_rate, str(DEFAULT_GST_RATE))
    gst = Decimal("0") if zero_tax else paise(taxable * rate / 100)
    inter = is_inter_state(data, home_state_code) and not zero_tax
    cgst, sgst, igst = gst_split(gst, inter)
    raw_total = paise(taxable + gst)
    total = rupees(raw_total)
    round_off = (total - raw_total).quantize(Decimal("0.01"))
    return {
        "line_totals": line_totals,
        "items_subtotal": items_subtotal,
        "other_charges": other,
        "taxable": taxable,
        "gst_rate": rate,
        "gst": gst,
        "raw_total": raw_total,
        "round_off": round_off,
        "total": total,
        "inter_state": inter,
        "cgst": cgst, "sgst": sgst, "igst": igst,
    }


def split_inclusive_total(total, gst_rate, inter_state=False):
    """Taxable/GST split for a GST-inclusive total (e.g. a web order price)."""
    total = dec(total)
    rate = dec(gst_rate, str(DEFAULT_GST_RATE))
    taxable = (total * 100 / (100 + rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if rate else total
    gst = total - taxable
    cgst, sgst, igst = gst_split(gst, inter_state)
    return {"taxable": taxable, "gst_rate": rate, "gst": gst, "total": total,
            "inter_state": inter_state, "cgst": cgst, "sgst": sgst, "igst": igst}


def home_state_code():
    from core.services.settings import get_settings_data

    company = (get_settings_data() or {}).get("company") or {}
    return str(company.get("stateCode") or DEFAULT_HOME_STATE_CODE).strip() or DEFAULT_HOME_STATE_CODE


def default_gst_rate():
    from core.services.settings import get_settings_data

    tax = (get_settings_data() or {}).get("tax") or {}
    return dec(tax.get("gstRate"), str(DEFAULT_GST_RATE))


def apply_tax_metadata(metadata, result):
    metadata = dict(metadata or {})
    half = float(result["gst_rate"] / 2)
    metadata.update({
        "supplyType": "INTER_STATE" if result["inter_state"] else "INTRA_STATE",
        "cgstRate": 0.0 if result["inter_state"] else half,
        "sgstRate": 0.0 if result["inter_state"] else half,
        "igstRate": float(result["gst_rate"]) if result["inter_state"] else 0.0,
        "cgstAmount": float(result["cgst"]),
        "sgstAmount": float(result["sgst"]),
        "igstAmount": float(result["igst"]),
        "rawTotal": float(result.get("raw_total", result["total"])),
        "roundOff": float(result.get("round_off", 0)),
        "grandTotal": float(result["total"]),
    })
    if "other_charges" in result:
        metadata["otherChargesTotal"] = float(result["other_charges"])
    return metadata
