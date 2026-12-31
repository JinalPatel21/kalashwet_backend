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


def post_split_receipts(invoice, rows, received_now, entry_date=None, partner_id=""):
    """At billing: one receipt per mode; the rows must add up to the money received now."""
    _check_split_total(rows, received_now)
    for row in rows:
        post_receipt(invoice, row["amount"], mode=row["mode"], entry_date=entry_date, note=row["reference"], partner_id=partner_id)


def sync_split_receipts(invoice, rows, paid_change, partner_id=""):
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
                     note=("Payment collected later" if amount > 0 else "Correction") + (f" ({reference})" if reference else ""),
                     partner_id=partner_id)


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


def _sync_receipt_partner(invoice, entry, amount, mode, partner_id=""):
    """Mirror a bill payment/refund into PartnerTransaction when a Partner handled it."""
    raw_pid = str(partner_id or "").strip()
    if not raw_pid:
        return "", ""
    from accounting.models import PartnerTransaction
    from orders.utils import _resolve_partner_name

    pid, pname = _resolve_partner_name(raw_pid)
    if not pid:
        return "", ""
    received = amount > 0
    PartnerTransaction.objects.create(
        partner_id=pid,
        partner_name=pname,
        tx_type="PERSONAL_COLLECTION" if received else "POCKET_EXPENSE",
        amount=abs(amount),
        tx_date=entry.entry_date,
        status="HELD",
        description=(
            f"Bill {invoice.invoice_number} payment ({invoice.customer_name or 'Customer'})"
            if received
            else f"Bill {invoice.invoice_number} refund/adjustment ({invoice.customer_name or 'Customer'})"
        )[:300],
        extra={
            "invoiceId": str(invoice.pk),
            "invoiceNumber": invoice.invoice_number,
            "ledgerEntryId": str(entry.pk),
            "paymentMode": mode,
        },
    )
    return pid, pname


def post_receipt(invoice, amount, mode=None, entry_date=None, note="", partner_id=""):
    """Record money received (amount > 0) or given back / corrected (amount < 0) on a bill."""
    from core.base import make_code
    from karigar.models import PartyLedgerEntry

    amount = _dec(amount).quantize(Decimal("0.01"))
    if amount == 0:
        return None
    received = amount > 0
    mode = mode or payment_mode(invoice)
    when = entry_date or date.today().isoformat()
    resolved_pid_in = str(partner_id if partner_id not in (None, "") else ((invoice.metadata or {}).get("partnerId") or "")).strip()
    extra = {"invoiceId": str(invoice.pk), "invoiceNumber": invoice.invoice_number}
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
        extra=extra,
    )
    pid, pname = _sync_receipt_partner(invoice, entry, amount, mode, partner_id=resolved_pid_in)
    if pid:
        entry.extra = {**extra, "partnerId": pid, "partnerName": pname}
        entry.save(update_fields=["extra", "updated_at"])
    invoice.payments = list(invoice.payments or []) + [{
        "id": entry.voucher_no, "date": when, "amount": float(amount), "mode": mode,
        "ledgerEntryId": str(entry.pk), "note": note,
        **({"partnerId": pid, "partnerName": pname} if pid else {}),
    }]
    invoice.save(update_fields=["payments", "updated_at"])
    return entry


def receipts_for(invoice):
    from karigar.models import PartyLedgerEntry

    return PartyLedgerEntry.objects.active().filter(
        category__startswith=PAYMENT_CATEGORY, extra__invoiceId=str(invoice.pk))


def remove_receipts(invoice):
    """A deleted bill takes its receipts (and any refunds / partner entries) out of the cashbook too."""
    from accounting.models import PartnerTransaction
    from karigar.models import PartyLedgerEntry

    for entry in PartyLedgerEntry.objects.active().filter(extra__invoiceId=str(invoice.pk)):
        entry.is_active = False
        entry.save(update_fields=["is_active", "updated_at"])
    PartnerTransaction.objects.active().filter(extra__invoiceId=str(invoice.pk)).update(is_active=False)


def _zero_rate_pure_gold_summary(invoice):
    """Sum pure 24K gold due across active, non-silver items whose gold rate & value are 0."""
    from core.metals import SILVER, metal_of_purity
    from inventory.services import resolve_purity_percentage

    pure_grams = 0.0
    net_grams = 0.0
    purities = []
    pcts = []
    designs = []
    for item in (invoice.items or []):
        if not isinstance(item, dict) or item.get("isReturned"):
            continue
        purity = str(item.get("goldPurity") or item.get("purity") or "").strip()
        if metal_of_purity(purity) == SILVER:
            continue
        net_wt = float(_dec(item.get("netWeightGrams")))
        gold_rate = float(_dec(item.get("goldRatePerGram")))
        gold_val = float(_dec(item.get("goldValue")))
        if net_wt > 0 and gold_rate == 0 and gold_val == 0:
            explicit_tunch = _dec(item.get("tunch"))
            if explicit_tunch > 0:
                pct = float(explicit_tunch)
            else:
                pct = float(resolve_purity_percentage(purity) or Decimal("75.0"))
            pure_grams += round(net_wt * pct / 100.0, 3)
            net_grams += net_wt
            if purity and purity not in purities:
                purities.append(purity)
            pcts.append(pct)
            d_no = str(item.get("designNumber") or "").strip()
            if d_no and d_no not in designs:
                designs.append(d_no)
    return {
        "pure_grams": round(pure_grams, 3),
        "net_grams": round(net_grams, 3),
        "purity_label": ", ".join(purities) if purities else "24K",
        "avg_pct": round(sum(pcts) / len(pcts), 2) if pcts else 100.0,
        "design_number": ", ".join(designs),
    }


def sync_pure_gold_due(invoice):
    """Keep customer pure-gold ledger debit in sync when a bill charges 0 for gold.

    - Active bill with zero-rate gold items (> 0g): ensure a single CUSTOMER_GOLD_DUE
      DEBIT exists on the customer's ledger (reusing any pre-existing order-linked row
      so an order like Dharitri's never gets duplicated).
    - Inactive bill or all gold items priced (> 0): deactivate any invoice-created
      CUSTOMER_GOLD_DUE row while leaving pre-existing order-level rows intact unless
      rate is explicitly priced on an invoice without order-level ownership.
    """
    from karigar.models import PartyLedgerEntry
    from karigar.services.parties import find_or_create_customer_party, record_party_action

    summary = _zero_rate_pure_gold_summary(invoice)
    pure_grams = summary["pure_grams"]

    inv_entries = list(
        PartyLedgerEntry.objects.active().filter(
            category="CUSTOMER_GOLD_DUE",
            extra__invoiceId=str(invoice.pk),
        ).order_by("id")
    )
    from django.db.models import Q

    order_q = Q()
    if invoice.order_id:
        order_q |= Q(order_id=str(invoice.order_id))
    if invoice.order_number:
        order_q |= Q(extra__orderNumber=str(invoice.order_number).strip())
    if invoice.invoice_number:
        order_q |= Q(extra__invoiceNumber=str(invoice.invoice_number).strip())
    order_entries = []
    if order_q:
        order_entries = list(
            PartyLedgerEntry.objects.active().filter(order_q, category="CUSTOMER_GOLD_DUE").order_by("id")
        )

    if not invoice.is_active or pure_grams <= 0:
        for entry in inv_entries:
            entry.is_active = False
            entry.save(update_fields=["is_active", "updated_at"])
        meta = dict(invoice.metadata or {})
        if invoice.is_active and meta.get("goldSettlementMode") == "PURE_GOLD_RETURN":
            meta["goldSettlementMode"] = "CASH"
            meta["pureGoldDueGrams"] = 0
            invoice.metadata = meta
            invoice.save(update_fields=["metadata", "updated_at"])
        return None

    meta = dict(invoice.metadata or {})
    meta["goldSettlementMode"] = "PURE_GOLD_RETURN"
    meta["pureGoldDueGrams"] = pure_grams
    meta["goldRate24k"] = 0
    invoice.metadata = meta
    invoice.save(update_fields=["metadata", "updated_at"])

    cust_meta = meta.get("customer") if isinstance(meta.get("customer"), dict) else {}
    party = find_or_create_customer_party(
        invoice.customer_name or "Walk-in Customer",
        phone=invoice.customer_phone or cust_meta.get("phone") or "",
        city=cust_meta.get("state") or "",
        address=getattr(invoice, "customer_address", "") or cust_meta.get("address") or "",
    )

    existing = inv_entries[0] if inv_entries else (order_entries[0] if order_entries else None)
    if existing:
        is_invoice_owned = bool(inv_entries) or bool((existing.extra or {}).get("autoCreatedByInvoice"))
        extra = {
            **(existing.extra or {}),
            "pureGoldGrams": pure_grams,
            "sourcePurity": summary["purity_label"],
            "sourcePurityPercentage": summary["avg_pct"],
            "sourceNetWeightGrams": summary["net_grams"],
            "invoiceNumber": invoice.invoice_number,
        }
        if invoice.order_number:
            extra.setdefault("orderNumber", invoice.order_number)
        if is_invoice_owned:
            extra["invoiceId"] = str(invoice.pk)
            extra["autoCreatedByInvoice"] = True
        else:
            extra["linkedInvoiceId"] = str(invoice.pk)
        existing.party_id = party.pk
        existing.party_name = party.name
        existing.gold_weight_grams = Decimal(str(pure_grams))
        existing.net_weight_grams = Decimal(str(summary["net_grams"] or pure_grams))
        existing.order_id = str(invoice.order_id or existing.order_id or "")
        if summary["design_number"]:
            existing.design_number = summary["design_number"]
        existing.extra = extra
        existing.save()
        for extra_dup in inv_entries[1:]:
            extra_dup.is_active = False
            extra_dup.save(update_fields=["is_active", "updated_at"])
        entry = existing
    else:
        entry_date = (str(invoice.invoice_date or "").strip()[:10]) or date.today().isoformat()
        ref_label = invoice.order_number or invoice.invoice_number
        voucher, err = record_party_action(
            party.pk,
            {
                "entryDate": entry_date,
                "pureGoldGrams": pure_grams,
                "rawWeightGrams": summary["net_grams"],
                "goldPurity": summary["purity_label"],
                "purity": summary["purity_label"],
                "purityPercentage": summary["avg_pct"],
                "orderId": str(invoice.order_id or ""),
                "orderNumber": invoice.order_number or "",
                "invoiceNumber": invoice.invoice_number or "",
                "designNumber": summary["design_number"],
                "description": f"Pure gold (24K) due for {ref_label} ({summary['net_grams']:.3f}g @ {summary['avg_pct']:.2f}%)",
            },
            "charge-customer-gold",
        )
        if err or not voucher:
            raise serializers.ValidationError({"goldDue": err or "Could not record pure gold due in customer ledger."})
        entry = PartyLedgerEntry.objects.filter(voucher_no=voucher.get("voucherNo")).first()
        if entry:
            entry.extra = {
                **(entry.extra or {}),
                "invoiceId": str(invoice.pk),
                "invoiceNumber": invoice.invoice_number,
                "autoCreatedByInvoice": True,
            }
            entry.save(update_fields=["extra", "updated_at"])

    if invoice.order_id:
        from orders.models import ManufacturingOrder
        order_obj = ManufacturingOrder.objects.filter(pk=invoice.order_id).first()
        if order_obj:
            wf = dict(order_obj.workflow or {})
            wf["goldSettlement"] = {
                "mode": "PURE_GOLD_RETURN",
                "partyId": str(party.pk),
                "partyName": party.name,
                "pureGoldGrams": pure_grams,
                "purityPercentage": summary["avg_pct"],
                "voucherNo": entry.voucher_no if entry else "",
                "invoiceNumber": invoice.invoice_number,
            }
            order_obj.workflow = wf
            order_obj.save(update_fields=["workflow", "updated_at"])
    return entry
