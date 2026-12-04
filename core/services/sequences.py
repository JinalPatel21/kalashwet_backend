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


def invoice_prefix():
    from core.services.settings import get_settings_data

    tax = get_settings_data().get("tax") or {}
    return str(tax.get("invoicePrefix") or "INV-KW").strip() or "INV-KW"


def next_invoice_number(prefix=None):
    """Consecutive GST invoice serial, per prefix (a new FY prefix restarts at 1)."""
    from billing.models import TaxInvoice

    prefix = prefix or invoice_prefix()
    head = f"{prefix}-"

    def seed():
        existing = TaxInvoice.objects.filter(invoice_number__startswith=head).values_list("invoice_number", flat=True)
        return _max_numeric_suffix(existing, head)

    return f"{head}{next_value(f'invoice:{prefix}', seed):05d}"


def next_order_number():
    """Storefront order number: KW + yymmdd + per-day counter (e.g. KW2612040007)."""
    from orders.models import Order

    head = f"KW{timezone.localdate():%y%m%d}"

    def seed():
        existing = Order.objects.filter(number__startswith=head).values_list("number", flat=True)
        return _max_numeric_suffix(existing, head)

    return f"{head}{next_value(f'order:{head}', seed):04d}"
