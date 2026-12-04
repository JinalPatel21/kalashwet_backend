"""Recompute totals for invoices saved without them (stored at Rs.0).

The ERP billing desk never sent invoice totals, so invoices it created were
stored with total, taxable value and GST all 0. This recomputes them from the
stored line items and other charges using the same arithmetic the desk shows
on screen (billing.totals), and fixes payment status / balance due.

Dry run by default; pass --apply to write. Each change is logged in the
invoice's metadata under "totalsCorrection".
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from billing import totals as T
from billing.models import TaxInvoice

CENT = Decimal("0.01")


class Command(BaseCommand):
    help = "Recompute totals for invoices stored with a zero total (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the corrected totals.")

    def handle(self, *args, apply=False, **options):
        home = T.home_state_code()
        candidates = TaxInvoice.objects.filter(total_amount=0).order_by("id")
        fixed = skipped = 0
        for invoice in candidates:
            meta = dict(invoice.metadata or {})
            items = [item for item in (invoice.items or []) if isinstance(item, dict)]
            data = {**meta, "items": items}
            result = T.compute_from_items(data, invoice.gst_rate, home)
            if result["total"] <= 0:
                skipped += 1
                self.stdout.write(f"skip {invoice.invoice_number}: no priced items")
                continue

            total = result["total"].quantize(CENT)
            paid = Decimal(invoice.paid_amount or 0)
            status = "PAID" if paid >= total else ("PARTIAL" if paid > 0 else "UNPAID")
            self.stdout.write(
                f"{'fix ' if apply else 'would fix'} {invoice.invoice_number}: "
                f"taxable {result['taxable']} + GST {result['gst']} = {total}; "
                f"paid {paid}; status {invoice.payment_status} -> {status}"
            )
            fixed += 1
            if not apply:
                continue

            with transaction.atomic():
                locked = TaxInvoice.objects.select_for_update().get(pk=invoice.pk)
                if locked.total_amount != 0:
                    continue
                line_totals = iter(result["line_totals"])
                locked.items = [
                    {**item, "totalAmount": float(next(line_totals))} if isinstance(item, dict) else item
                    for item in (locked.items or [])
                ]
                locked.subtotal = result["taxable"].quantize(CENT)
                locked.taxable_amount = result["taxable"].quantize(CENT)
                locked.gst_rate = result["gst_rate"].quantize(CENT)
                locked.gst_amount = result["gst"].quantize(CENT)
                locked.total_amount = total
                locked.payment_status = status
                if locked.status in ("PAID", "PARTIAL", "UNPAID"):
                    locked.status = status
                new_meta = T.apply_tax_metadata(locked.metadata, result)
                new_meta["balanceDue"] = float(max(Decimal("0"), total - paid))
                new_meta["totalsCorrection"] = {
                    "at": timezone.now().isoformat(),
                    "previousTotal": 0.0,
                    "reason": "Totals recomputed from line items (invoice was stored at 0).",
                }
                locked.metadata = new_meta
                locked.save()

        verb = "Fixed" if apply else "Would fix"
        self.stdout.write(self.style.SUCCESS(f"{verb} {fixed} invoice(s); skipped {skipped}."))
        if fixed and not apply:
            self.stdout.write("Run again with --apply to write these changes.")
