"""Collision-free document numbers backed by core.DocumentSequence."""
import re

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import DocumentSequence


def next_value(key, seed=None):
    """Atomically issue the next integer for `key`.

    `seed` is called once, when the key is first used, to return the value
    already consumed (e.g. the highest existing number), so new numbering
    continues from historical data instead of restarting at 1.
    """
    with transaction.atomic():
        row = DocumentSequence.objects.select_for_update().filter(key=key).first()
        if row is None:
            start = int(seed() or 0) if seed else 0
            try:
                with transaction.atomic():
                    row = DocumentSequence.objects.create(key=key, last_value=start)
            except IntegrityError:
                pass  # created concurrently; lock the winner's row below
            row = DocumentSequence.objects.select_for_update().get(key=key)
        row.last_value += 1
        row.save(update_fields=["last_value", "updated_at"])
        return row.last_value


def _max_numeric_suffix(values, prefix):
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    best = 0
    for value in values:
        match = pattern.match(value or "")
        if match:
            best = max(best, int(match.group(1)))
    return best


def company_short_code():
    """Short brand prefix from Settings > Company (e.g. 'KW' for Kalashwet)."""
    try:
        from core.services.settings import get_settings_data

        company = get_settings_data().get("company") or {}
        cleaned = re.sub(r"[^A-Z0-9]", "", str(company.get("shortCode") or "").upper())[:6]
        return cleaned or "KW"
    except Exception:
        return "KW"


CODE_TAG_MAP = {
    "KS-ORD": "ORD",
    "ORD": "ORD",
    "DIA": "DIA",
    "LOT": "DIA",
    "ASSORT": "AST",
    "REBOX": "RBX",
    "BULL": "BUL",
    "SLV": "SLV",
    "SCRAP": "SCR",
    "REF": "REF",
    "JWL": "JWL",
    "TAG": "TAG",
    "JOB": "JOB",
    "KAR-ISS": "KIS",
    "KAR-RET": "KRT",
    "KAR-DIA": "KDI",
    "KAR-DRT": "KDR",
    "VOUCH": "VCH",
    "LED": "LED",
    "OGV": "OGV",
    "PO": "PO",
    "GRN": "GRN",
    "QT": "QT",
    "INV": "INV",
    "PAY": "PAY",
}


def _code_tag(prefix):
    raw = str(prefix or "").strip().upper()
    if raw in CODE_TAG_MAP:
        return CODE_TAG_MAP[raw]
    cleaned = re.sub(r"[^A-Z0-9]", "", raw)[:6]
    return cleaned or "DOC"


def _seed_document_code(tag, head):
    """Inspect historical rows for the given short tag so numbering continues smoothly."""
    if tag == "ORD":
        from orders.models import ManufacturingOrder
        vals = list(ManufacturingOrder.objects.values_list("order_number", flat=True))
        brand = company_short_code()
        return max(
            _max_numeric_suffix(vals, head),
            _max_numeric_suffix(vals, f"{brand}-ORD-"),
        )
    if tag == "DIA":
        from inventory.models import DiamondLot
        vals = DiamondLot.objects.filter(lot_number__startswith=head).values_list("lot_number", flat=True)
        return _max_numeric_suffix(vals, head)
    if tag in ("BUL", "SLV", "SCR", "REF"):
        from inventory.models import BullionStock
        vals = BullionStock.objects.filter(batch_number__startswith=head).values_list("batch_number", flat=True)
        return _max_numeric_suffix(vals, head)
    if tag == "JWL":
        from inventory.models import JewelleryStock
        vals = JewelleryStock.objects.filter(sku__startswith=head).values_list("sku", flat=True)
        return _max_numeric_suffix(vals, head)
    if tag == "TAG":
        from inventory.models import JewelleryStock
        vals = JewelleryStock.objects.filter(tag_number__startswith=head).values_list("tag_number", flat=True)
        return _max_numeric_suffix(vals, head)
    if tag == "JOB":
        from orders.models import JobCard
        vals = JobCard.objects.filter(job_card_number__startswith=head).values_list("job_card_number", flat=True)
        return _max_numeric_suffix(vals, head)
    if tag == "QT":
        from billing.models import Quotation
        vals = Quotation.objects.filter(quotation_number__startswith=head).values_list("quotation_number", flat=True)
        return _max_numeric_suffix(vals, head)
    return 0


def next_document_code(prefix):
    """Sequential document code: <BRAND>-<TAG>-001 (or <BRAND>-001 for manufacturing orders)."""
    brand = company_short_code()
    tag = _code_tag(prefix)
    head = f"{brand}-" if tag == "ORD" else f"{brand}-{tag}-"

    def seed():
        return _seed_document_code(tag, head)

    seq = next_value(f"doc:{brand}:{tag}", seed)
    return f"{head}{seq:03d}"


def invoice_prefix():
    from core.services.settings import get_settings_data

    tax = get_settings_data().get("tax") or {}
    return str(tax.get("invoicePrefix") or f"{company_short_code()}-INV").strip() or f"{company_short_code()}-INV"


def next_invoice_number(prefix=None):
    """Consecutive GST invoice serial, per prefix (a new FY prefix restarts at 1)."""
    from billing.models import TaxInvoice

    prefix = prefix or invoice_prefix()
    head = f"{prefix}-"

    def seed():
        existing = TaxInvoice.objects.filter(invoice_number__startswith=head).values_list("invoice_number", flat=True)
        return _max_numeric_suffix(existing, head)

    return f"{head}{next_value(f'invoice:{prefix}', seed):03d}"


def next_order_number():
    """Short storefront order number: <BRAND>-WEB-001 (e.g. KW-WEB-001)."""
    from orders.models import Order

    head = f"{company_short_code()}-WEB-"

    def seed():
        existing = Order.objects.filter(number__startswith=head).values_list("number", flat=True)
        return _max_numeric_suffix(existing, head)

    return f"{head}{next_value(f'order:{head}', seed):03d}"


def note_used_code(code):
    """A code saved from outside next_document_code (typed, or worked out on screen):
    move its counter past it, so the server never hands the same number out again."""
    raw = str(code or "").strip().upper()
    match = re.match(r"^([A-Z0-9]{1,6})-([A-Z0-9]{1,6})-(\d{1,9})$", raw)
    if match:
        brand, tag, number = match.group(1), match.group(2), int(match.group(3))
    else:
        short_match = re.match(r"^([A-Z0-9]{1,6})-(\d{1,9})$", raw)
        if not short_match:
            return
        brand, tag, number = short_match.group(1), "ORD", int(short_match.group(2))
    key = f"doc:{brand}:{tag}"
    with transaction.atomic():
        row = DocumentSequence.objects.select_for_update().filter(key=key).first()
        if row is None:
            try:
                with transaction.atomic():
                    DocumentSequence.objects.create(key=key, last_value=number)
            except IntegrityError:
                row = DocumentSequence.objects.select_for_update().get(key=key)
        if row is not None and row.last_value < number:
            row.last_value = number
            row.save(update_fields=["last_value", "updated_at"])
