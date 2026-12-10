"""What a bill does to stock and to the cashbook.

* Stock: a showroom piece put on a bill (by stockId, or by an exact tag
  number) is marked SOLD with a SALE movement; it returns to IN_STOCK when it
  is taken off the bill or the bill is deleted. A piece already sold on
  another bill is refused.
* Money: every rupee actually received on a bill becomes a customer receipt
  (PartyLedgerEntry INVOICE_PAYMENT, CREDIT), which is what the Daily
  Cashbook reads. Credits that are not new money are left out: old gold,
  saving scheme, customer rate-booking advance, wallet, and an order's
  advance carried onto its bill (that advance was received on the order).
"""
from datetime import date
from decimal import Decimal

from rest_framework import serializers

PAYMENT_CATEGORY = "INVOICE_PAYMENT"
SOLD_STATES = {"SOLD", "DELIVERED"}


def _dec(value):
    try:
        return Decimal(str(value or 0))
    except Exception:  # noqa: BLE001 - bad input counts as zero
        return Decimal("0")


# ---------------------------------------------------------------- stock ----

def _pieces_on_bill(invoice):
    """Showroom pieces referenced by the bill's lines."""
    from inventory.models import JewelleryStock

    ids, tags = set(), set()
    for line in invoice.items or []:
        if not isinstance(line, dict) or line.get("returned"):
            continue  # a returned line's piece came back on a credit note
        stock_id = str(line.get("stockId") or "").strip()
        tag = str(line.get("tagNumber") or "").strip()
        if stock_id.isdigit():
            ids.add(int(stock_id))
        elif tag:
            tags.add(tag.upper())
    pieces = list(JewelleryStock.objects.active().select_for_update().filter(pk__in=ids)) if ids else []
    for tag in tags:
        match = JewelleryStock.objects.active().select_for_update().filter(tag_number__iexact=tag).first()
        if match and match.pk not in {p.pk for p in pieces}:
            pieces.append(match)
    return pieces


def _sold_on(piece):
    return str((piece.extra or {}).get("invoiceNumber") or "")


def _same_customer(name_a, phone_a, name_b, phone_b):
    digits = lambda v: "".join(ch for ch in str(v or "") if ch.isdigit())[-10:]  # noqa: E731
    if digits(phone_a) and digits(phone_b):
        return digits(phone_a) == digits(phone_b)
    return str(name_a or "").strip().lower() == str(name_b or "").strip().lower()


def _check_not_reserved_for_other(piece, invoice):
    """A piece made for a customer's order is kept for that customer until the order is billed."""
    order_id = str((piece.extra or {}).get("orderId") or "")
    if not order_id.isdigit() or str(invoice.order_id or "") == order_id:
        return
    from orders.models import ManufacturingOrder

    order = ManufacturingOrder.objects.active().filter(pk=int(order_id)).first()
    if not order or (order.workflow or {}).get("invoiceId") or str(order.status or "").upper() == "CANCELLED":
        return
    if not _same_customer(order.customer_name, order.customer_phone, invoice.customer_name, invoice.customer_phone):
        raise serializers.ValidationError({
            "items": f"{piece.tag_number or piece.sku or 'This piece'} is kept for order {order.order_number} "
                     f"({order.customer_name or 'customer'}). Bill it to that customer, or cancel the order first."
        })


def sync_sold_stock(invoice):
    """Make stock match the bill: pieces on it SOLD, pieces taken off it back IN_STOCK."""
    from inventory.models import JewelleryStock, StockMovement

    number = invoice.invoice_number
    on_bill = _pieces_on_bill(invoice) if invoice.is_active else []
    keep = {p.pk for p in on_bill}
    order_stock_id = ""
    if invoice.order_id:
        from orders.models import ManufacturingOrder
        ord_obj = ManufacturingOrder.objects.filter(pk=invoice.order_id).only("workflow").first()
        if ord_obj and isinstance(ord_obj.workflow, dict):
            order_stock_id = str((ord_obj.workflow.get("stockData") or {}).get("stockId") or "")

    for piece in on_bill:
        sold_ref = _sold_on(piece)
        if piece.status in SOLD_STATES and sold_ref == number:
            continue
        if piece.status in SOLD_STATES and not sold_ref and order_stock_id and str(piece.pk) == order_stock_id:
            piece.extra = {**(piece.extra or {}), "invoiceNumber": number}
            piece.save(update_fields=["extra", "updated_at"])
            continue
        if piece.status in SOLD_STATES or piece.status == "EXHAUSTED":
            other = sold_ref
            raise serializers.ValidationError({
                "items": f"{piece.tag_number or piece.sku or 'This piece'} is already sold"
                         + (f" on bill {other}." if other else ".")
            })
        _check_not_reserved_for_other(piece, invoice)
        piece.extra = {**(piece.extra or {}), "invoiceNumber": number, "soldAt": date.today().isoformat(),
                       "statusBeforeSale": piece.status}
        piece.status = "SOLD"
        piece.save(update_fields=["status", "extra", "updated_at"])
        StockMovement.objects.create(
            category="jewellery", item_id=str(piece.pk), sku_or_lot=piece.sku or piece.tag_number,
            movement_type="SALE", weight_delta=-piece.net_weight_grams, carats_delta=-piece.diamond_carats,
            reference_number=number, note=f"Sold on bill {number}",
        )
        linked_order_id = str((piece.extra or {}).get("orderId") or invoice.order_id or "")
        if linked_order_id.isdigit():
            from orders.models import ManufacturingOrder
            ord_obj = ManufacturingOrder.objects.active().filter(pk=int(linked_order_id)).first()
            if ord_obj:
                wf = dict(ord_obj.workflow or {})
                if not wf.get("invoiceId"):
                    wf["invoiceId"] = str(invoice.pk)
                    wf["invoiceNumber"] = number
                    wf["invoicedAt"] = date.today().isoformat()
                    ord_obj.workflow = wf
                    ord_obj.status = "COMPLETED_INVOICED"
                    ord_obj.save(update_fields=["status", "workflow", "updated_at"])

    # Pieces this bill sold earlier but no longer carries.
    for piece in JewelleryStock.objects.active().select_for_update().filter(
            status__in=SOLD_STATES, extra__invoiceNumber=number).exclude(pk__in=keep):
        extra = dict(piece.extra or {})
        piece.status = extra.pop("statusBeforeSale", None) or "IN_STOCK"
        extra.pop("invoiceNumber", None)
        extra.pop("soldAt", None)
        piece.extra = extra
        piece.save(update_fields=["status", "extra", "updated_at"])
        StockMovement.objects.create(
            category="jewellery", item_id=str(piece.pk), sku_or_lot=piece.sku or piece.tag_number,
            movement_type="SALE_REVERSED", weight_delta=piece.net_weight_grams, carats_delta=piece.diamond_carats,
            reference_number=number, note=f"Back in stock: removed from bill {number}",
        )


# ---------------------------------------------------------------- money ----

def order_advance_carried(invoice):
    """Money already received on the booked order this bill comes from."""
    from orders.models import ManufacturingOrder

    number = (invoice.order_number or "").strip()
    order = invoice.order or (
        ManufacturingOrder.objects.active().filter(order_number__iexact=number).first() if number else None)
    return _dec(order.paid_amount) if order else Decimal("0")


def payment_mode(invoice, fallback="Cash"):
    mode = str((invoice.metadata or {}).get("paymentMode") or fallback)
    return fallback if is_split(invoice.metadata) else mode


# ------------------------------------------------------- split payment ----
# One bill paid several ways (e.g. Cash 30,000 + UPI 20,000): paymentMode is
# "Split" and metadata.paymentSplits lists [{mode, amount, reference}]. The
# rows are the money received on the bill by each mode (an order's carried
# advance and credits like old gold are not in them); each mode gets its own
# cashbook receipt.

SPLIT = "Split"


def is_split(meta):
    return str((meta or {}).get("paymentMode") or "").strip().lower() == "split"


def clean_splits(rows):
    """Valid rows only, one per mode (same mode added together)."""
    merged = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        mode = str(row.get("mode") or "").strip()
        amount = _dec(row.get("amount")).quantize(Decimal("0.01"))
        if not mode or amount == 0:
            continue
        if mode.lower() == "split":
            raise serializers.ValidationError({"paymentSplits": "Choose a real payment mode (Cash, UPI...) for each split row."})
        key = mode.lower()
        if key not in merged:
            merged[key] = {"mode": mode, "amount": Decimal("0"), "reference": ""}
        merged[key]["amount"] += amount
        reference = str(row.get("reference") or "").strip()
        if reference:
            merged[key]["reference"] = ", ".join(filter(None, [merged[key]["reference"], reference]))
    rows = [r for r in merged.values() if r["amount"] != 0]
    if any(r["amount"] < 0 for r in rows):
        raise serializers.ValidationError({"paymentSplits": "A split amount can't be below zero."})
    return rows


def splits_for_storage(rows):
    return [{"mode": r["mode"], "amount": float(r["amount"]), "reference": r["reference"]} for r in rows]


def cash_in_payment(meta, paid):
    """The cash part of what was paid (for the ₹2 lakh cash limit, Sec 269ST)."""
    meta = meta or {}
    if is_split(meta):
        return sum((r["amount"] for r in clean_splits(meta.get("paymentSplits")) if "cash" in r["mode"].lower()),
                   Decimal("0"))
    return _dec(paid) if "cash" in str(meta.get("paymentMode") or "").lower() else Decimal("0")


def received_by_mode(invoice):
    """Money booked in the cashbook for this bill, per payment mode."""
    totals = {}  # lower-case mode -> [mode as written, amount]
    for entry in receipts_for(invoice):
        mode = str(entry.payment_mode or "Cash").strip()
        row = totals.setdefault(mode.lower(), [mode, Decimal("0")])
        row[1] += _dec(entry.amount) if entry.transaction_type == "CREDIT" else -_dec(entry.amount)
    return totals


def _check_split_total(rows, expected):
    total = sum((r["amount"] for r in rows), Decimal("0"))
    if abs(total - _dec(expected)) > Decimal("0.5"):
        raise serializers.ValidationError({"paymentSplits": (
            f"Split amounts add up to ₹{total:,.2f} but the money received is ₹{_dec(expected):,.2f}. "
            "Make the rows add up to the amount paid.")})


def post_split_receipts(invoice, rows, received_now, entry_date=None):
    """At billing: one receipt per mode; the rows must add up to the money received now."""
    _check_split_total(rows, received_now)
    for row in rows:
        post_receipt(invoice, row["amount"], mode=row["mode"], entry_date=entry_date, note=row["reference"])


def sync_split_receipts(invoice, rows, paid_change):
    """Bill edited in split mode: book only what changed for each mode."""
    booked = received_by_mode(invoice)
    target = {r["mode"].lower(): r for r in rows}
    diffs = []
    for key in set(booked) | set(target):
        want = target[key]["amount"] if key in target else Decimal("0")
        have = booked[key][1] if key in booked else Decimal("0")
        if want != have:
            diffs.append((target[key]["mode"] if key in target else booked[key][0], want - have,
                          target[key]["reference"] if key in target else ""))
    change_by_rows = sum((d[1] for d in diffs), Decimal("0"))
    if abs(change_by_rows - _dec(paid_change)) > Decimal("0.5"):
        raise serializers.ValidationError({"paymentSplits": (
            f"The split rows change the money received by ₹{change_by_rows:,.2f}, but the amount paid "
            f"changed by ₹{_dec(paid_change):,.2f}. Make the rows add up to the amount paid.")})
    for mode, amount, reference in diffs:
        post_receipt(invoice, amount, mode=mode,
                     note=("Payment collected later" if amount > 0 else "Correction") + (f" ({reference})" if reference else ""))


def add_to_splits(meta, mode, amount):
    """A single-mode payment (e.g. Advance ±) on a split bill becomes part of its rows."""
    rows = clean_splits(meta.get("paymentSplits"))
    key = str(mode or "Cash").strip()
    for row in rows:
        if row["mode"].lower() == key.lower():
            row["amount"] += _dec(amount)
            break
    else:
        rows.append({"mode": key, "amount": _dec(amount), "reference": ""})
    return splits_for_storage([r for r in rows if r["amount"] > 0])


def post_receipt(invoice, amount, mode=None, entry_date=None, note=""):
    """Record money received (amount > 0) or given back / corrected (amount < 0) on a bill."""
    from core.base import make_code
    from karigar.models import PartyLedgerEntry

    amount = _dec(amount).quantize(Decimal("0.01"))
    if amount == 0:
        return None
    received = amount > 0
    mode = mode or payment_mode(invoice)
    when = entry_date or date.today().isoformat()
    entry = PartyLedgerEntry.objects.create(
        voucher_no=make_code("RCPT"),
        entry_date=when,
        transaction_type="CREDIT" if received else "DEBIT",
        category=PAYMENT_CATEGORY if received else f"{PAYMENT_CATEGORY}_REVERSAL",
        amount=abs(amount),
        party_name=invoice.customer_name or "Walk-in Customer",
        party_type="CUSTOMER",
        payment_mode=mode,
        description=(f"Received on bill {invoice.invoice_number}" if received
                     else f"Correction on bill {invoice.invoice_number} (payment reduced)"),
        notes=note,
        extra={"invoiceId": str(invoice.pk), "invoiceNumber": invoice.invoice_number},
    )
    invoice.payments = list(invoice.payments or []) + [{
        "id": entry.voucher_no, "date": when, "amount": float(amount), "mode": mode,
        "ledgerEntryId": str(entry.pk), "note": note,
    }]
    invoice.save(update_fields=["payments", "updated_at"])
    return entry


def receipts_for(invoice):
    from karigar.models import PartyLedgerEntry

    return PartyLedgerEntry.objects.active().filter(
        category__startswith=PAYMENT_CATEGORY, extra__invoiceId=str(invoice.pk))


def remove_receipts(invoice):
    """A deleted bill takes its receipts (and any refunds) out of the cashbook too."""
    from karigar.models import PartyLedgerEntry

    for entry in PartyLedgerEntry.objects.active().filter(extra__invoiceId=str(invoice.pk)):
        entry.is_active = False
        entry.save(update_fields=["is_active", "updated_at"])
