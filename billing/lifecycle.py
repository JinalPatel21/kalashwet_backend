"""After a bill is made: cancel it, lock it, take goods back.

* Cancel (#4): a GST bill is never deleted, because its serial number must
  stay in the books. It is cancelled with a reason: it stays in the bill list
  as CANCELLED, leaves sales and GST reports, its pieces go back to stock and
  the money received is paid back (a refund entry on the cancel date; the
  day the money came in is not rewritten).
* Lock (#5): bills dated on or before Settings > Tax > "Lock bills up to"
  (the period whose GST return is filed) cannot be changed, cancelled or
  deleted. Collecting payment and sales returns are still allowed.
* Sales return (#3): one bill line comes back. A credit note with its own
  serial (CN-KW-00001...) is issued with the GST reversed, the piece goes to
  QC / repair / scrap, the credit first clears what the customer still owes
  and the rest is paid back (cash, UPI, bank) or kept in the customer wallet.
"""
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from rest_framework import serializers

from billing import posting
from core.base import make_code
from billing import totals as T

CENT = Decimal("0.01")
WALLET_MODES = {"WALLET", "CUSTOMER WALLET", "CUSTOMER_WALLET", "STORE CREDIT"}
RETURN_DISPOSITIONS = {
    # disposition: (stock status, QC status of the return)
    "RESTOCK_AFTER_QC": ("QC_HOLD", "PENDING_QC"),
    "RESTOCK": ("IN_STOCK", "PASSED"),
    "REPAIR": ("IN_REPAIR", "REPAIR"),
    "SCRAP": ("SCRAP", "SCRAP"),
}


def _money(value):
    return posting._dec(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _today():
    return date.today().isoformat()


def _fail(message, field="invoice"):
    raise serializers.ValidationError({field: message})


# ------------------------------------------------------------ bill state ----

def is_gst_bill(invoice):
    meta = invoice.metadata or {}
    if _money(invoice.gst_amount) > 0:
        return True
    return not T.is_zero_tax({"invoiceType": meta.get("invoiceType"), "applyGst": meta.get("applyGst")})


def is_cancelled(invoice):
    return str(invoice.status or "").upper() == "CANCELLED"


def lock_date():
    from core.services.settings import get_settings_data

    value = str((get_settings_data().get("tax") or {}).get("lockBillsUpTo") or "").strip()[:10]
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def is_locked(invoice, locked_until=None):
    until = lock_date() if locked_until is None else locked_until
    bill_date = str(invoice.invoice_date or "")[:10]
    return bool(until and bill_date and bill_date <= until)


def lock_message(invoice):
    return (f"Bill {invoice.invoice_number} is locked: bills up to {lock_date()} are closed "
            "(GST return filed). You can still collect payment or make a sales return.")


def _line_key(line):
    if not isinstance(line, dict):
        return None
    return (str(line.get("stockId") or ""), str(line.get("tagNumber") or "").upper(),
            str(_money(line.get("totalAmount", line.get("amount")))))


def check_update_allowed(invoice, validated_data):
    """Refuse changes a cancelled, locked or returned bill must not take (may drop unchanged items)."""
    if is_cancelled(invoice):
        _fail(f"Bill {invoice.invoice_number} is cancelled and cannot be changed.")
    changed = []
    if "items" in validated_data:
        if [_line_key(x) for x in validated_data["items"] or []] != [_line_key(x) for x in invoice.items or []]:
            changed.append("items")
        else:
            # Same lines sent back by the edit form: keep the stored ones and
            # their return marks, so a returned piece is never sold again.
            validated_data.pop("items")
    for field in ("total_amount", "gst_amount", "taxable_amount"):
        if field in validated_data and _money(validated_data[field]) != _money(getattr(invoice, field)):
            changed.append(field)
    for field in ("invoice_number", "invoice_date", "customer_name", "customer_gstin"):
        if field in validated_data and str(validated_data[field] or "") != str(getattr(invoice, field) or ""):
            changed.append(field)
    if not changed:
        return
    if is_locked(invoice):
        _fail(lock_message(invoice))
    if invoice.returns and ("items" in changed or "total_amount" in changed):
        _fail(f"Bill {invoice.invoice_number} has a sales return, so its items can't be changed. "
              "Make another sales return instead.")


def check_delete_allowed(invoice):
    if is_cancelled(invoice):
        _fail(f"Bill {invoice.invoice_number} is already cancelled.")
    if is_gst_bill(invoice):
        _fail("A GST bill can't be deleted: its number must stay in the GST records. "
              "Use 'Cancel Bill' and give a reason.")
    if is_locked(invoice):
        _fail(lock_message(invoice))
    if invoice.returns:
        _fail(f"Bill {invoice.invoice_number} has a sales return and can't be deleted.")


# ----------------------------------------------------------- paying back ----

def _crm_customer(invoice):
    from crm.models import CustomerProfile

    meta = invoice.metadata or {}
    crm_id = str(meta.get("crmCustomerId") or "")
    if crm_id.isdigit():
        found = CustomerProfile.objects.active().filter(pk=int(crm_id)).first()
        if found:
            return found
    phone = (invoice.customer_phone or "").strip()
    if phone:
        return CustomerProfile.objects.active().filter(phone=phone).first()
    return None


def is_wallet(mode):
    return str(mode or "").strip().upper() in WALLET_MODES


def pay_back(invoice, amount, mode, when, category, reason, reference="", partner_id=""):
    """Give money back to the customer: a cashbook payment, or customer wallet credit."""
    amount = _money(amount)
    if amount <= 0:
        return None
    mode = str(mode or "Cash").strip() or "Cash"
    record = {"id": reference or make_code("RFND"), "amount": float(amount), "date": when,
              "mode": mode, "reason": reason, "category": category}
    if is_wallet(mode):
        from crm.models import LoyaltyTransaction

        customer = _crm_customer(invoice)
        if customer is None:
            _fail("This customer is not saved in Customers (CRM), so there is no wallet. "
                  "Choose Cash, UPI or Bank instead.", "refundMode")
        customer.wallet_balance = _money(customer.wallet_balance) + amount
        customer.save(update_fields=["wallet_balance", "updated_at"])
        LoyaltyTransaction.objects.create(
            customer=customer, tx_type="WALLET_CREDIT", points_delta=0, amount_delta=amount, tx_date=when,
            reference=reference or invoice.invoice_number, notes=f"{reason} (bill {invoice.invoice_number})")
        record["mode"] = "Customer Wallet"
    else:
        from accounting.services.partners import record_partner_cashflow
        from karigar.models import PartyLedgerEntry

        entry_extra = {"invoiceId": str(invoice.pk), "invoiceNumber": invoice.invoice_number, "reference": reference}
        if str(partner_id or "").strip():
            entry_extra["partnerId"] = str(partner_id).strip()
        entry = PartyLedgerEntry.objects.create(
            voucher_no=make_code("PAY"), entry_date=when, transaction_type="DEBIT", category=category,
            amount=amount, party_name=invoice.customer_name or "Walk-in Customer", party_type="CUSTOMER",
            payment_mode=mode, description=f"{reason} - bill {invoice.invoice_number}", notes=reference,
            extra=entry_extra)
        record["ledgerEntryId"] = str(entry.pk)
        ptx = record_partner_cashflow(
            partner_id, "POCKET_EXPENSE", amount, when,
            f"Refund bill {invoice.invoice_number} ({invoice.customer_name or 'Customer'}): {reason}",
            extra={"invoiceId": str(invoice.pk), "invoiceNumber": invoice.invoice_number,
                   "ledgerEntryId": str(entry.pk), "paymentMode": mode, "isRefund": True},
        )
        if ptx:
            record["partnerTxId"] = str(ptx.pk)
            record["partnerId"] = ptx.partner_id
            record["partnerName"] = ptx.partner_name
    invoice.refunds = list(invoice.refunds or []) + [record]
    invoice.refunded_amount = _money(invoice.refunded_amount) + amount
    return record


def cash_received(invoice):
    """Money this bill actually took in and still holds (receipts less what was paid back)."""
    from karigar.models import PartyLedgerEntry

    net = Decimal("0")
    for row in PartyLedgerEntry.objects.active().filter(extra__invoiceId=str(invoice.pk)):
        net += _money(row.amount) if row.transaction_type == "CREDIT" else -_money(row.amount)
    wallet_back = sum((_money(r.get("amount")) for r in invoice.refunds or []
                       if isinstance(r, dict) and r.get("mode") == "Customer Wallet"), Decimal("0"))
    return max(Decimal("0"), net - wallet_back)


# ---------------------------------------------------------------- cancel ----

@transaction.atomic
def cancel_invoice(invoice, payload):
    from billing.models import TaxInvoice

    invoice = TaxInvoice.objects.select_for_update().get(pk=invoice.pk)
    reason = str(payload.get("reason") or "").strip()
    if is_cancelled(invoice):
        _fail(f"Bill {invoice.invoice_number} is already cancelled.")
    if not reason:
        _fail("Please write why this bill is cancelled.", "reason")
    if is_locked(invoice):
        _fail(lock_message(invoice) + " Use a sales return (credit note) instead of cancelling.")
    if invoice.returns:
        _fail(f"Bill {invoice.invoice_number} already has a sales return. Return the other items instead.")

    when = str(payload.get("cancelDate") or _today())[:10]
    meta = dict(invoice.metadata or {})
    refund = cash_received(invoice)
    record = pay_back(invoice, refund, payload.get("refundMode") or posting.payment_mode(invoice), when,
                      "BILL_CANCEL_REFUND", f"Refund for cancelled bill ({reason})")

    # Restore CRM credits that were consumed when this bill was generated.
    restored = {}
    wallet_used = _money(meta.get("walletApplied"))
    crm_customer = _crm_customer(invoice)
    if crm_customer is not None:
        from crm.models import LoyaltyTransaction
        changed_cust = False
        if wallet_used > 0:
            crm_customer.wallet_balance = _money(crm_customer.wallet_balance) + wallet_used
            LoyaltyTransaction.objects.create(
                customer=crm_customer, tx_type="WALLET_CREDIT", points_delta=0, amount_delta=wallet_used,
                tx_date=when, reference=invoice.invoice_number,
                notes=f"Restored from cancelled bill {invoice.invoice_number}",
            )
            restored["Wallet balance"] = float(wallet_used)
            changed_cust = True
        earned_row = LoyaltyTransaction.objects.filter(
            customer=crm_customer, tx_type="EARN", reference=invoice.invoice_number,
        ).first()
        if earned_row and earned_row.points_delta > 0 and crm_customer.loyalty_points >= earned_row.points_delta:
            crm_customer.loyalty_points -= earned_row.points_delta
            LoyaltyTransaction.objects.create(
                customer=crm_customer, tx_type="REDEEM", points_delta=-earned_row.points_delta,
                amount_delta=Decimal("0.00"), tx_date=when, reference=invoice.invoice_number,
                notes=f"Points reversed on cancelled bill {invoice.invoice_number}",
            )
            changed_cust = True
        if changed_cust:
            crm_customer.save(update_fields=["wallet_balance", "loyalty_points", "updated_at"])

    scheme_id = str(meta.get("schemeEnrollmentId") or "")
    if scheme_id.isdigit():
        from crm.models import SchemeEnrollment
        enrollment = SchemeEnrollment.objects.active().select_related("plan").filter(pk=int(scheme_id)).first()
        if enrollment and enrollment.redeemed_invoice_id == invoice.invoice_number:
            matured = enrollment.plan and enrollment.paid_months >= enrollment.plan.duration_months
            enrollment.status = "MATURED" if matured else "ACTIVE"
            enrollment.redeemed_invoice_id = ""
            enrollment.save(update_fields=["status", "redeemed_invoice_id", "updated_at"])
            restored["Saving scheme"] = float(_money(meta.get("schemeCreditApplied")))

    rb_id = str(meta.get("rateBookingId") or "")
    if rb_id.isdigit():
        from crm.models import CustomerRateBooking
        booking = CustomerRateBooking.objects.active().filter(pk=int(rb_id)).first()
        if booking and booking.settled_invoice_id == invoice.invoice_number:
            booking.status = "ACTIVE"
            booking.settled_invoice_id = ""
            booking.save(update_fields=["status", "settled_invoice_id", "updated_at"])
            restored["Gold rate booking"] = float(_money(meta.get("rateBookingAdvanceApplied")))

    og_id = str(meta.get("oldGoldVoucherId") or "")
    if og_id.isdigit():
        from accounting.models import OldGoldVoucher
        og = OldGoldVoucher.objects.active().filter(pk=int(og_id)).first()
        if og and og.related_order_number == invoice.invoice_number and og.settlement_type == "INVOICE_ADJUSTED":
            og.settlement_type = "ORDER_ADJUSTMENT"
            og.related_order_number = ""
            og.save(update_fields=["settlement_type", "related_order_number", "updated_at"])
            restored["Old gold voucher"] = float(_money(meta.get("oldGoldApplied")))

    not_cash = {
        "Order advance (stays on the order)": posting.order_advance_carried(invoice),
        **({"Old gold": meta.get("oldGoldApplied")} if "Old gold voucher" not in restored else {}),
        **({"Saving scheme": meta.get("schemeCreditApplied")} if "Saving scheme" not in restored else {}),
        **({"Gold rate booking advance": meta.get("rateBookingAdvanceApplied")} if "Gold rate booking" not in restored else {}),
        **({"Wallet used": meta.get("walletApplied")} if "Wallet balance" not in restored else {}),
    }
    meta.update({
        "cancelled": True, "cancelReason": reason, "cancelledOn": when,
        "statusBeforeCancel": invoice.status, "cancelRefund": float(refund),
        "cancelRefundMode": record["mode"] if record else "",
        "creditsRestored": restored,
        "creditsToSettleByHand": {k: float(_money(v)) for k, v in not_cash.items() if _money(v) > 0},
    })
    invoice.metadata = meta
    invoice.status = "CANCELLED"
    invoice.payment_status = "CANCELLED"
    # Out of sales and GST reports, but kept (the list still shows it).
    invoice.is_active = False
    invoice.save()
    posting.sync_sold_stock(invoice)
    posting.sync_pure_gold_due(invoice)
    return invoice


# ------------------------------------------------------------ sales return ----

def next_credit_note_number():
    from core.services.sequences import _max_numeric_suffix, next_value
    from core.services.settings import get_settings_data
    from operations.models import SalesReturn

    prefix = str((get_settings_data().get("tax") or {}).get("creditNotePrefix") or "CN-KW").strip() or "CN-KW"
    head = f"{prefix}-"

    def seed():
        numbers = [str((x or {}).get("creditNoteNumber") or "") for x in SalesReturn.objects.values_list("extra", flat=True)]
        return _max_numeric_suffix(numbers, head)

    return f"{head}{next_value(f'credit-note:{prefix}', seed):05d}"


def gst_share(invoice):
    taxable = _money(invoice.taxable_amount)
    return (_money(invoice.gst_amount) / taxable) if taxable > 0 else Decimal("0")


def _line_value(line):
    if isinstance(line, dict) and line.get("totalAmount") not in (None, ""):
        return posting._dec(line.get("totalAmount"))
    return T.item_total(line)


def line_value_with_gst(invoice, line):
    """Most a return of this line can credit: its price with its GST share.
    Online-shop bills store prices with GST already in; never more than is
    left on the bill after earlier returns."""
    value = _line_value(line)
    lines_sum = sum((_line_value(x) for x in invoice.items or [] if isinstance(x, dict)), Decimal("0"))
    gst_included = abs(lines_sum - _money(invoice.total_amount)) < 1
    with_gst = value if gst_included else value * (1 + gst_share(invoice))
    left = _money(invoice.total_amount) - credit_note_total(invoice)
    return max(Decimal("0"), min(_money(with_gst), left))


def credit_note_total(invoice):
    """Value (with GST) of everything returned on this bill."""
    return _money((invoice.metadata or {}).get("creditNoteTotal"))


def credit_note_taxable(invoice):
    return sum((_money(r.get("taxableValue")) for r in invoice.returns or [] if isinstance(r, dict)), Decimal("0"))


def amount_due(invoice):
    """What the customer still owes: bill less returns, less money kept (paid - paid back).
    The one rule every report uses."""
    kept = _money(invoice.paid_amount) - _money(invoice.refunded_amount)
    return max(Decimal("0"), _money(invoice.total_amount) - credit_note_total(invoice) - kept)


def balance_due(invoice):
    return amount_due(invoice)


def _piece_for_line(line):
    from inventory.models import JewelleryStock

    stock_id = str(line.get("stockId") or "").strip()
    tag = str(line.get("tagNumber") or "").strip()
    qs = JewelleryStock.objects.active().select_for_update()
    if stock_id.isdigit():
        return qs.filter(pk=int(stock_id)).first()
    if tag:
        return qs.filter(tag_number__iexact=tag).first()
    return None


@transaction.atomic
def create_sales_return(data):
    from billing.models import TaxInvoice
    from inventory.models import StockMovement
    from operations.models import SalesReturn

    invoice_id = str(data.get("invoiceId") or data.get("invoice_id") or "").strip()
    invoice = TaxInvoice.objects.select_for_update().filter(pk=int(invoice_id)).first() if invoice_id.isdigit() else None
    if invoice is None or (not invoice.is_active and not is_cancelled(invoice)):
        _fail("Choose the bill the item was sold on.", "invoiceId")
    if is_cancelled(invoice):
        _fail(f"Bill {invoice.invoice_number} is cancelled; nothing can be returned on it.", "invoiceId")
    items = list(invoice.items or [])
    try:
        index = int(data.get("lineIndex"))
        if index < 0:
            raise IndexError
        line = items[index]
    except (TypeError, ValueError, IndexError):
        _fail("Choose the item that came back.", "lineIndex")
    if not isinstance(line, dict):
        _fail("Choose the item that came back.", "lineIndex")
    if line.get("returned"):
        _fail(f"This item was already returned (credit note {line.get('creditNoteNumber') or ''}).", "lineIndex")
    reason = str(data.get("reason") or "").strip()
    if not reason:
        _fail("Please write why the item came back.", "reason")
    disposition = str(data.get("disposition") or "RESTOCK_AFTER_QC").upper()
    if disposition not in RETURN_DISPOSITIONS:
        disposition = "RESTOCK_AFTER_QC"

    max_credit = line_value_with_gst(invoice, line)
    credit = _money(data.get("amount") or data.get("refundAmount") or max_credit)
    if max_credit < credit <= max_credit + Decimal("0.05"):
        credit = max_credit  # paisa rounding between screen and server
    if credit <= 0 or credit > max_credit:
        _fail(f"Credit amount must be between ₹1 and ₹{max_credit:,.2f} (item value with GST).", "amount")
    share = gst_share(invoice)
    taxable = _money(credit / (1 + share))
    gst = credit - taxable
    when = str(data.get("returnDate") or _today())[:10]
    return_number = data.get("returnNumber") or make_code("RET")
    credit_note = next_credit_note_number()

    # 1. Money: first clear what the customer still owes on this bill, pay back the rest.
    adjusted = min(credit, balance_due(invoice))
    refund = credit - adjusted
    mode = data.get("refundMode") or "Cash"
    payment = pay_back(invoice, refund, mode, when, "SALES_RETURN_REFUND",
                       f"Sales return {credit_note}", reference=credit_note)

    # 2. Stock: the piece leaves 'sold' and waits for QC / repair / scrap.
    piece = _piece_for_line(line)
    if piece is not None and piece.status in posting.SOLD_STATES and \
            posting._sold_on(piece) not in ("", invoice.invoice_number):
        piece = None  # the same tag is now sold on another bill: leave that sale alone
    stock_status, qc_status = RETURN_DISPOSITIONS[disposition]
    if piece is not None:
        extra = dict(piece.extra or {})
        for key in ("invoiceNumber", "soldAt", "statusBeforeSale"):
            extra.pop(key, None)
        extra.update({"returnedFrom": invoice.invoice_number, "returnNumber": return_number,
                      "creditNoteNumber": credit_note})
        piece.extra = extra
        piece.status = stock_status
        fields = ["status", "extra", "updated_at"]
        if data.get("location"):
            piece.location = str(data["location"])
            fields.append("location")
        piece.save(update_fields=fields)
        StockMovement.objects.create(
            category="jewellery", item_id=str(piece.pk), sku_or_lot=piece.sku or piece.tag_number,
            movement_type="SALE_RETURN", weight_delta=piece.net_weight_grams, carats_delta=piece.diamond_carats,
            reference_number=credit_note, note=f"Customer return on bill {invoice.invoice_number}: {reason}",
        )

    # 3. The bill remembers the return; the line is never sold again from this bill.
    items[index] = {**line, "returned": True, "returnNumber": return_number, "creditNoteNumber": credit_note}
    meta = dict(invoice.metadata or {})
    meta["returnsAdjustedAgainstDue"] = float(_money(meta.get("returnsAdjustedAgainstDue")) + adjusted)
    meta["creditNoteTotal"] = float(_money(meta.get("creditNoteTotal")) + credit)
    summary = {
        "returnNumber": return_number, "creditNoteNumber": credit_note, "date": when, "lineIndex": index,
        "description": line.get("description") or line.get("designNumber") or f"Item {index + 1}",
        "creditAmount": float(credit), "taxableValue": float(taxable), "gstAmount": float(gst),
        "adjustedAgainstDue": float(adjusted), "refundAmount": float(refund),
        "refundMode": payment["mode"] if payment else "", "reason": reason,
    }
    invoice.items = items
    invoice.returns = list(invoice.returns or []) + [summary]
    invoice.metadata = meta
    if all(isinstance(x, dict) and x.get("returned") for x in items):
        invoice.payment_status = "RETURNED"
    invoice.save()

    return SalesReturn.objects.create(
        return_number=return_number, invoice=invoice, invoice_number=invoice.invoice_number,
        customer_name=invoice.customer_name, return_date=when, refund_amount=credit,
        qc_status=qc_status, restock_category="jewellery",
        restock_item_id=str(piece.pk) if piece else "",
        restocked=bool(piece) and stock_status == "IN_STOCK",
        reason=reason, items=[line],
        extra={**summary, "itemDescription": summary["description"], "disposition": disposition,
               "isGstBill": is_gst_bill(invoice), "customerGstin": invoice.customer_gstin,
               "invoiceDate": invoice.invoice_date, "gstRate": float(invoice.gst_rate or 0)},
    )
