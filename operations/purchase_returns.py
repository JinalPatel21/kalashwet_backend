"""Purchase return (#7): goods sent back to a supplier, with a debit note.

* One line of a purchase bill goes back: a jewellery piece whole, or part of
  a gold bar (grams) or a diamond lot (carats). Stock goes down; goods that
  were already sold, used or issued to a karigar can't be returned.
* A debit note with its own serial (DN-KW-00001...) reverses the GST on the
  value returned, so input tax credit (GSTR-3B) goes down.
* Money: the debit note first reduces what is still owed on that bill (and
  the supplier's dues); anything above that is money the supplier pays back,
  which reaches the Daily Cashbook as money in.
* The dealer's passbook shows the debit note (and grams / carats sent back).
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from rest_framework import serializers

CENT = Decimal("0.01")
JEWELLERY_RETURNABLE = {"IN_STOCK", "ON_DISPLAY", "IN_VAULT", "AVAILABLE", "QC_HOLD"}
RETURNED_STATUS = "RETURNED_TO_SUPPLIER"


def _dec(value):
    try:
        return Decimal(str(value if value not in (None, "") else 0))
    except Exception:  # noqa: BLE001 - bad input counts as zero
        return Decimal("0")


def _money(value):
    return _dec(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _fail(message, field="purchaseId"):
    raise serializers.ValidationError({field: message})


# ------------------------------------------------------------ bill lines ----

def _kind(raw, receipt):
    cat = str(raw.get("category") or receipt.category or "jewellery").lower()
    if cat in ("bullion", "gold", "silver"):
        return "bullion"
    if cat in ("diamonds", "diamond"):
        return "diamonds"
    return "jewellery"


def _quantity(raw, kind):
    if kind == "bullion":
        return _dec(raw.get("weightGrams") or raw.get("weight_grams"))
    if kind == "diamonds":
        return _dec(raw.get("totalCarats") or raw.get("total_carats") or raw.get("carats"))
    return Decimal("1")


def _raw_value(raw, kind):
    for key in ("totalCost", "totalPurchaseCost", "total_purchase_cost", "amount", "costPrice", "cost_price"):
        if _dec(raw.get(key)) > 0:
            return _dec(raw.get(key))
    if kind == "bullion":
        return _quantity(raw, kind) * _dec(raw.get("ratePerGram") or raw.get("rate_per_gram"))
    if kind == "diamonds":
        return _quantity(raw, kind) * _dec(raw.get("ratePerCarat") or raw.get("rate_per_carat"))
    return Decimal("0")


def _description(raw, kind):
    if kind == "bullion":
        return raw.get("metalType") or raw.get("batchNumber") or "Gold bullion"
    if kind == "diamonds":
        return f"Diamond lot {raw.get('lotNumber') or ''} {raw.get('shape') or ''}".strip()
    return raw.get("title") or raw.get("name") or raw.get("tagNumber") or "Jewellery piece"


def subtotal_of(receipt):
    extra = receipt.extra or {}
    if _dec(extra.get("subtotal")) > 0:
        return _dec(extra["subtotal"])
    return _dec(receipt.total_amount) - _dec(extra.get("taxAmount"))


def gst_rate_of(receipt):
    """GST charged on the bill as a fraction of its value (0.03 for 3%)."""
    extra = receipt.extra or {}
    subtotal = subtotal_of(receipt)
    if _dec(extra.get("taxAmount")) > 0 and subtotal > 0:
        return _dec(extra["taxAmount"]) / subtotal
    return _dec(extra.get("gstPercent")) / 100


def purchase_lines(receipt):
    """The bill's lines with their value (before GST) and what was already sent back."""
    extra = receipt.extra or {}
    stock_ids = list(extra.get("createdStockIds") or [])
    returned = extra.get("returnedLines") or {}
    dict_items = [raw for raw in receipt.items or [] if isinstance(raw, dict)]
    lines = []
    for index, raw in enumerate(dict_items):
        kind = _kind(raw, receipt)
        lines.append({"index": index, "kind": kind, "raw": raw, "qty": _quantity(raw, kind),
                      "value": _raw_value(raw, kind), "description": _description(raw, kind),
                      "stockId": str(stock_ids[index]) if index < len(stock_ids) else "",
                      "returnedQty": _dec((returned.get(str(index)) or {}).get("qty")),
                      "returnedValue": _dec((returned.get(str(index)) or {}).get("value"))})
    # Line values are scaled so they add up to the bill's value before GST.
    raw_sum = sum((line["value"] for line in lines), Decimal("0"))
    subtotal = subtotal_of(receipt)
    if subtotal > 0 and raw_sum > 0:
        for line in lines:
            line["value"] = _money(line["value"] * subtotal / raw_sum)
    elif subtotal > 0 and len(lines) == 1:
        lines[0]["value"] = _money(subtotal)
    return lines


def debit_note_total(receipt):
    return _money((receipt.extra or {}).get("debitNoteTotal"))


def purchase_due(receipt):
    """Still owed to the supplier on this bill: bill less debit notes, less money kept by them."""
    extra = receipt.extra or {}
    kept = _money(receipt.paid_amount) - _money(extra.get("refundReceived"))
    return max(Decimal("0"), _money(receipt.total_amount) - debit_note_total(receipt) - kept)


def lines_for_screen(receipt):
    rate = gst_rate_of(receipt)
    rows = []
    for line in purchase_lines(receipt):
        left_qty = line["qty"] - line["returnedQty"]
        left_value = line["value"] - line["returnedValue"]
        rows.append({
            "index": line["index"], "kind": line["kind"], "description": line["description"],
            "quantity": float(line["qty"]), "unit": {"bullion": "g", "diamonds": "ct"}.get(line["kind"], "pc"),
            "returnedQuantity": float(line["returnedQty"]), "quantityLeft": float(max(Decimal("0"), left_qty)),
            "value": float(line["value"]), "valueLeft": float(max(Decimal("0"), left_value)),
            "gstRate": float(rate), "hasStock": bool(line["stockId"]),
        })
    return rows


# ----------------------------------------------------------------- stock ----

def _take_back_stock(line, quantity, debit_note):
    """Reduce the stock that came on this line. Refuses goods already sold or used."""
    from inventory.models import BullionStock, DiamondLot, JewelleryStock, StockMovement

    kind, stock_id = line["kind"], line["stockId"]
    if not stock_id.isdigit():
        return None
    if kind == "bullion":
        bar = BullionStock.objects.select_for_update().filter(pk=int(stock_id), is_active=True).first()
        if bar is None or bar.status != "IN_STOCK" or _dec(bar.weight_grams) < quantity:
            have = _dec(bar.weight_grams) if bar is not None and bar.status == "IN_STOCK" else Decimal("0")
            word = "silver" if bar is not None and bar.metal == "SILVER" else "gold"
            _fail(f"Only {have:,.3f} g of this {word} is still in the vault (the rest was issued or used).", "quantity")
        share = quantity / _dec(bar.weight_grams)
        fine_back = (_dec(bar.fine_weight_grams) * share).quantize(Decimal("0.001"))
        bar.weight_grams = _dec(bar.weight_grams) - quantity
        bar.fine_weight_grams = max(Decimal("0"), _dec(bar.fine_weight_grams) - fine_back)
        if bar.weight_grams <= 0:
            bar.status = RETURNED_STATUS
        bar.save(update_fields=["weight_grams", "fine_weight_grams", "status", "updated_at"])
        StockMovement.objects.create(category="bullion", item_id=stock_id, sku_or_lot=bar.batch_number,
                                     movement_type="PURCHASE_RETURN", weight_delta=-quantity,
                                     reference_number=debit_note, note=f"Returned to supplier ({debit_note})")
        return {"grams": quantity, "carats": Decimal("0"), "pieces": 0, "metal": bar.metal or "GOLD"}
    if kind == "diamonds":
        lot = DiamondLot.objects.select_for_update().filter(pk=int(stock_id), is_active=True).first()
        if lot is None or _dec(lot.available_carats) < quantity:
            have = _dec(lot.available_carats) if lot is not None else Decimal("0")
            _fail(f"Only {have:,.3f} ct of this lot is still in the safe (the rest was issued or used).", "quantity")
        pieces = 0
        if lot.available_pieces and _dec(lot.available_carats) > 0:
            pieces = min(lot.available_pieces, int((quantity / _dec(lot.available_carats) * lot.available_pieces)
                                                    .quantize(Decimal("1"), rounding=ROUND_HALF_UP)))
        lot.available_carats = _dec(lot.available_carats) - quantity
        lot.total_carats = max(Decimal("0"), _dec(lot.total_carats) - quantity)
        lot.available_pieces = max(0, lot.available_pieces - pieces)
        lot.total_pieces = max(0, lot.total_pieces - pieces)
        if lot.available_carats <= 0:
            lot.status = RETURNED_STATUS
        lot.save(update_fields=["available_carats", "total_carats", "available_pieces", "total_pieces",
                                "status", "updated_at"])
        StockMovement.objects.create(category="diamonds", item_id=stock_id, sku_or_lot=lot.lot_number,
                                     movement_type="PURCHASE_RETURN", carats_delta=-quantity,
                                     reference_number=debit_note, note=f"Returned to supplier ({debit_note})")
        return {"grams": Decimal("0"), "carats": quantity, "pieces": pieces}
    piece = JewelleryStock.objects.select_for_update().filter(pk=int(stock_id), is_active=True).first()
    if piece is None or piece.status not in JEWELLERY_RETURNABLE:
        status = piece.status if piece is not None else "not found"
        _fail(f"This piece can't go back to the supplier: it is {status}.", "lineIndex")
    piece.status = RETURNED_STATUS
    piece.extra = {**(piece.extra or {}), "debitNoteNumber": debit_note}
    piece.save(update_fields=["status", "extra", "updated_at"])
    StockMovement.objects.create(category="jewellery", item_id=stock_id, sku_or_lot=piece.sku or piece.tag_number,
                                 movement_type="PURCHASE_RETURN", weight_delta=-_dec(piece.net_weight_grams),
                                 carats_delta=-_dec(piece.diamond_carats), reference_number=debit_note,
                                 note=f"Returned to supplier ({debit_note})")
    return {"grams": _dec(piece.net_weight_grams), "carats": _dec(piece.diamond_carats),
            "pieces": piece.diamond_pieces}


# ---------------------------------------------------------- debit note ----

def next_debit_note_number():
    from core.services.sequences import _max_numeric_suffix, next_value
    from core.services.settings import get_settings_data
    from operations.models import PurchaseReturn

    prefix = str((get_settings_data().get("tax") or {}).get("debitNotePrefix") or "DN-KW").strip() or "DN-KW"
    head = f"{prefix}-"

    def seed():
        return _max_numeric_suffix(PurchaseReturn.objects.values_list("debit_note_number", flat=True), head)

    return f"{head}{next_value(f'debit-note:{prefix}', seed):05d}"


@transaction.atomic
def create_purchase_return(data):
    from core.base import make_code
    from karigar.models import PartyLedgerEntry
    from operations.models import PurchaseReceipt, PurchaseReturn, Supplier
    from operations.services import party_for_supplier

    purchase_id = str(data.get("purchaseId") or "").strip()
    receipt = PurchaseReceipt.objects.select_for_update().filter(
        pk=int(purchase_id), is_active=True).first() if purchase_id.isdigit() else None
    if receipt is None:
        _fail("Choose the purchase bill the goods came on.")
    lines = purchase_lines(receipt)
    try:
        index = int(data.get("lineIndex"))
        if index < 0:
            raise IndexError
        line = lines[index]
    except (TypeError, ValueError, IndexError):
        _fail("Choose the item that goes back.", "lineIndex")
    reason = str(data.get("reason") or "").strip()
    if not reason:
        _fail("Please write why the goods go back.", "reason")

    qty_left = line["qty"] - line["returnedQty"]
    value_left = line["value"] - line["returnedValue"]
    if qty_left <= 0 or value_left <= 0:
        _fail("This item was already sent back in full.", "lineIndex")
    if line["kind"] == "jewellery":
        quantity = Decimal("1")
    else:
        quantity = _dec(data.get("quantity")) if data.get("quantity") not in (None, "") else qty_left
        if quantity <= 0 or quantity > qty_left:
            unit = "g" if line["kind"] == "bullion" else "ct"
            _fail(f"Quantity must be between 0 and {qty_left:,.3f} {unit}.", "quantity")

    # Value before GST: what was typed, else the same share of the line's value.
    share_value = value_left if quantity >= qty_left else _money(line["value"] * quantity / line["qty"])
    taxable = _money(data.get("amount")) if data.get("amount") not in (None, "") else share_value
    if value_left < taxable <= value_left + Decimal("0.05"):
        taxable = value_left
    if taxable <= 0 or taxable > value_left:
        _fail(f"Value must be between ₹1 and ₹{value_left:,.2f} (before GST).", "amount")
    gst = _money(taxable * gst_rate_of(receipt))
    total = taxable + gst
    when = str(data.get("returnDate") or date.today().isoformat())[:10]
    debit_note = next_debit_note_number()
    return_number = make_code("PRET")

    moved = _take_back_stock(line, quantity, debit_note) or {"grams": Decimal("0"), "carats": Decimal("0"), "pieces": 0}

    # Money: first less to pay on this bill, then the supplier pays back the rest.
    adjusted = min(total, purchase_due(receipt))
    refund = total - adjusted
    mode = str(data.get("refundMode") or "Bank Transfer").strip() or "Bank Transfer"
    supplier = Supplier.objects.select_for_update().filter(pk=receipt.supplier_id).first() if receipt.supplier_id else None
    if supplier is not None and adjusted > 0:
        supplier.balance_due = max(Decimal("0"), _dec(supplier.balance_due) - adjusted)
        supplier.save(update_fields=["balance_due", "updated_at"])

    party = party_for_supplier(supplier)
    party_fields = {
        "party": party, "party_name": party.name if party else (receipt.supplier_name or "Supplier"),
        "party_type": party.party_type if party else "BULLION_SUPPLIER",
    }
    link = {"purchaseId": str(receipt.pk), "receiptNumber": receipt.receipt_number, "debitNoteNumber": debit_note}
    if party is not None:
        # Dealer khata: the bill amount (and grams / carats) come off what we bought.
        PartyLedgerEntry.objects.create(
            voucher_no=debit_note, entry_date=when, category="PURCHASE_RETURN", transaction_type="DEBIT",
            amount=total, gold_weight_grams=moved["grams"], metal=moved.get("metal") or "GOLD", diamond_carats=moved["carats"],
            diamond_pieces=moved["pieces"], payment_mode="Debit Note",
            description=f"Debit note {debit_note}: {line['description']} returned (bill {receipt.receipt_number})"[:300],
            notes=reason, extra={**link, "taxAmount": float(gst)}, **party_fields)
    if refund > 0:
        PartyLedgerEntry.objects.create(
            voucher_no=make_code("PRRF"), entry_date=when, category="PURCHASE_RETURN_REFUND",
            transaction_type="CREDIT", amount=refund, payment_mode=mode,
            description=f"Money back from supplier for debit note {debit_note}"[:300], notes=reason,
            extra=link, **party_fields)

    extra = dict(receipt.extra or {})
    returned = dict(extra.get("returnedLines") or {})
    done = returned.get(str(index)) or {}
    returned[str(index)] = {"qty": float(_dec(done.get("qty")) + quantity),
                            "value": float(_dec(done.get("value")) + taxable)}
    summary = {
        "returnNumber": return_number, "debitNoteNumber": debit_note, "date": when, "lineIndex": index,
        "description": line["description"], "quantity": float(quantity), "taxableValue": float(taxable),
        "gstAmount": float(gst), "totalAmount": float(total), "adjustedAgainstDue": float(adjusted),
        "refundAmount": float(refund), "refundMode": mode if refund > 0 else "", "reason": reason,
    }
    extra.update({
        "returnedLines": returned,
        "debitNoteTotal": float(debit_note_total(receipt) + total),
        "debitNoteTaxable": float(_money(extra.get("debitNoteTaxable")) + taxable),
        "refundReceived": float(_money(extra.get("refundReceived")) + refund),
        "returns": list(extra.get("returns") or []) + [summary],
    })
    receipt.extra = extra
    receipt.save(update_fields=["extra", "updated_at"])

    return PurchaseReturn.objects.create(
        return_number=return_number, debit_note_number=debit_note, purchase=receipt,
        receipt_number=receipt.receipt_number, supplier=supplier,
        supplier_name=receipt.supplier_name or (supplier.name if supplier else ""), return_date=when,
        taxable_amount=taxable, gst_amount=gst, total_amount=total, adjusted_against_due=adjusted,
        refund_amount=refund, refund_mode=mode if refund > 0 else "", reason=reason,
        items=[{**line["raw"], "returnedQuantity": float(quantity)}],
        extra={"description": line["description"], "kind": line["kind"], "quantity": float(quantity),
               "unit": {"bullion": "g", "diamonds": "ct"}.get(line["kind"], "pc"),
               "supplierGstin": supplier.gstin if supplier else "",
               "supplierInvoiceNumber": (receipt.extra or {}).get("supplierInvoiceNumber") or receipt.receipt_number,
               "purchaseDate": receipt.receipt_date, "gstPercent": float(gst_rate_of(receipt) * 100),
               "stockLinked": bool(line["stockId"])},
    )


def serialize(ret):
    return {
        "id": str(ret.pk), "returnNumber": ret.return_number, "debitNoteNumber": ret.debit_note_number,
        "purchaseId": str(ret.purchase_id or ""), "receiptNumber": ret.receipt_number,
        "supplierId": str(ret.supplier_id or ""), "supplierName": ret.supplier_name, "returnDate": ret.return_date,
        "taxableAmount": float(ret.taxable_amount), "gstAmount": float(ret.gst_amount),
        "totalAmount": float(ret.total_amount), "adjustedAgainstDue": float(ret.adjusted_against_due),
        "refundAmount": float(ret.refund_amount), "refundMode": ret.refund_mode, "reason": ret.reason,
        **(ret.extra or {}),
    }


def list_purchase_returns():
    from operations.models import PurchaseReturn

    return [serialize(r) for r in PurchaseReturn.objects.active()]
