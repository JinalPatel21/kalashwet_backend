from datetime import date
from decimal import Decimal
from django.db import transaction
from rest_framework.exceptions import ValidationError

from billing.models import Quotation, TaxInvoice
from billing.serializers import QuotationSerializer, TaxInvoiceSerializer
from core.base import make_code
from core.services.settings import get_settings_data
from orders.models import JobCard
from orders.utils import order_payload, save_manufacturing_order


def number(value, default=0):
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def estimate_invoice(body):
    settings_data = get_settings_data()
    gst = number(body.get("gstRate"), number((settings_data.get("tax") or {}).get("gstRate"), 3))
    items = body.get("items") or body.get("designItems") or []
    subtotal = 0
    for item in items:
        amount = item.get("totalAmount", item.get("amount", item.get("total", 0)))
        if not amount:
            amount = sum(number(item.get(key)) for key in ("metalAmount", "diamondAmount", "stoneAmount", "labourAmount"))
        subtotal += number(amount)
    tax = round(subtotal * gst / 100, 2) if body.get("includeGst", True) else 0
    return {
        "subtotal": round(subtotal, 2),
        "gstRate": gst,
        "gstAmount": tax,
        "totalAmount": round(subtotal + tax, 2),
        "items": items,
    }


def find_invoice(lookup):
    from django.db.models import Q

    # Cancelled bills can still be opened and printed (they can't be changed).
    qs = TaxInvoice.objects.filter(Q(is_active=True) | Q(status="CANCELLED"))
    if str(lookup).isdigit():
        obj = qs.filter(pk=int(lookup)).first()
        if obj:
            return obj
    return qs.filter(invoice_number=str(lookup)).first()


def find_quotation(lookup):
    qs = Quotation.objects.active()
    if str(lookup).isdigit():
        obj = qs.filter(pk=int(lookup)).first()
        if obj:
            return obj
    return qs.filter(quotation_number=str(lookup)).first()


@transaction.atomic
def apply_invoice_action(invoice_id, action, payload):
    invoice = find_invoice(invoice_id)
    if invoice is None:
        return None, None
    invoice = TaxInvoice.objects.select_for_update().get(pk=invoice.pk)
    body = dict(payload)
    if invoice.status == "CANCELLED":
        return None, f"Bill {invoice.invoice_number} is cancelled and cannot be changed."
    if action == "shipment":
        field_map = {
            "shipmentStatus": "shipment_status",
            "trackingNumber": "tracking_number",
            "courier": "courier",
            "shippedAt": "shipped_at",
            "deliveryDate": "delivery_date",
        }
        for src, dst in field_map.items():
            if src in body:
                setattr(invoice, dst, str(body[src] or ""))
        if body.get("status"):
            invoice.shipment_status = str(body["status"])
    elif action == "refund":
        # Extra money the customer paid on this bill, given back. It reaches
        # the Daily Cashbook as money paid out (or goes to the customer wallet).
        from billing import lifecycle
        from karigar.models import PartyLedgerEntry

        if body.get("reverseRefund"):
            excess = [r for r in invoice.refunds or [] if isinstance(r, dict) and r.get("category", "INVOICE_REFUND") == "INVOICE_REFUND"]
            if not excess:
                return None, "There is no refund to reverse on this bill."
            if any(r.get("mode") == "Customer Wallet" for r in excess):
                return None, "This refund went to the customer wallet; take it back from the wallet in Customers."
            ids = [r.get("ledgerEntryId") for r in excess if r.get("ledgerEntryId")]
            PartyLedgerEntry.objects.filter(pk__in=[int(i) for i in ids if str(i).isdigit()]).update(is_active=False)
            ptx_ids = [r.get("partnerTxId") for r in excess if r.get("partnerTxId")]
            if ptx_ids:
                from accounting.models import PartnerTransaction
                PartnerTransaction.objects.filter(pk__in=[int(i) for i in ptx_ids if str(i).isdigit()]).update(is_active=False)
            invoice.refunds = [r for r in invoice.refunds or [] if r not in excess]
            invoice.refunded_amount = Decimal(str(max(0.0, float(invoice.refunded_amount or 0) - sum(number(r.get("amount")) for r in excess))))
        else:
            amount = number(body.get("amount", body.get("refundAmount")))
            refundable = float(invoice.total_amount) - float(invoice.refunded_amount or 0)
            if amount <= 0 or amount > refundable + 0.005:
                return None, f"Refund amount must be positive and cannot exceed the remaining refundable amount (₹{max(0.0, refundable):,.2f})."
            try:
                lifecycle.pay_back(
                    invoice, amount, body.get("refundMode") or body.get("paymentMode") or body.get("mode") or "Cash",
                    str(body.get("refundDate") or date.today().isoformat())[:10], "INVOICE_REFUND",
                    body.get("reason") or body.get("notes") or "Refund of extra amount paid",
                    partner_id=str(body.get("partnerId") or "").strip())
            except ValidationError as exc:  # e.g. wallet chosen for a customer not in CRM
                detail = exc.detail
                return None, (str(next(iter(detail.values()))[0]) if isinstance(detail, dict) else str(detail))
        if not float(invoice.refunded_amount or 0):
            invoice.payment_status = "PAID" if invoice.paid_amount >= invoice.total_amount > 0 else invoice.payment_status
        else:
            invoice.payment_status = "REFUNDED" if invoice.refunded_amount >= invoice.total_amount else "PARTIAL_REFUND"
    invoice.save()
    return TaxInvoiceSerializer(invoice).data, None


@transaction.atomic
def convert_quotation(quotation_id, payload):
    quotation = find_quotation(quotation_id)
    if quotation is None:
        return None, None, None
    if quotation.converted_order_id is not None:
        return QuotationSerializer(quotation).data, None, "Quotation has already been converted."

    q_data = QuotationSerializer(quotation).data
    body = dict(payload)
    snapshot = q_data.get("pricingSnapshot") if isinstance(q_data.get("pricingSnapshot"), dict) else {}
    q_items = q_data.get("items") if isinstance(q_data.get("items"), list) else []
    lead_item = dict(q_items[0]) if q_items and isinstance(q_items[0], dict) else {}
    quoted_purity = (
        body.get("purity")
        or (body.get("specs") or {}).get("purity")
        or q_data.get("purity")
        or snapshot.get("metalPurity")
        or lead_item.get("goldPurity")
        or "18K"
    )
    quoted_specs = dict(q_data.get("specs") or {})
    quoted_specs.setdefault("purity", quoted_purity)
    if lead_item.get("category") and not quoted_specs.get("category"):
        quoted_specs["category"] = lead_item["category"]
    if lead_item.get("metalTone") and not quoted_specs.get("color"):
        quoted_specs["color"] = lead_item["metalTone"]
    if snapshot.get("goldRatePerGram") and not quoted_specs.get("goldRatePerGram"):
        quoted_specs["goldRatePerGram"] = snapshot["goldRatePerGram"]
    if snapshot.get("diamondQuality") and not quoted_specs.get("stonePreference"):
        quoted_specs["stonePreference"] = snapshot["diamondQuality"]
    if q_items:
        if not quoted_specs.get("grossWeightGrams"):
            quoted_specs["grossWeightGrams"] = round(sum(number(it.get("grossWeightGrams")) for it in q_items if isinstance(it, dict)), 3)
        if not quoted_specs.get("netWeightGrams"):
            quoted_specs["netWeightGrams"] = round(sum(number(it.get("netWeightGrams")) for it in q_items if isinstance(it, dict)), 3)
        if not quoted_specs.get("diamondCarats"):
            quoted_specs["diamondCarats"] = round(sum(number(it.get("diamondCarats")) for it in q_items if isinstance(it, dict)), 3)
        if not quoted_specs.get("diamondPieces"):
            quoted_specs["diamondPieces"] = int(sum(number(it.get("diamondPieces")) for it in q_items if isinstance(it, dict)))
    if isinstance(body.get("specs"), dict):
        quoted_specs.update(body["specs"])
    order = save_manufacturing_order({
        **q_data,
        "purity": quoted_purity,
        "title": lead_item.get("description") or lead_item.get("title") or q_data.get("title") or "Custom Order",
        "designNumber": lead_item.get("designNumber") or q_data.get("designNumber") or "",
        "specs": quoted_specs,
        **body,
        "orderNumber": body.get("orderNumber") or make_code("ORD"),
        "status": "BOOKED",
        "sourceQuotationId": str(quotation.pk),
    })
    quotation.converted_order = order
    quotation.status = "CONVERTED"
    quotation.save(update_fields=["converted_order", "status", "updated_at"])

    JobCard.objects.create(
        job_card_number=make_code("JOB"),
        order=order,
        order_number=order.order_number,
        status="BOOKED",
        stages=[],
    )
    return QuotationSerializer(quotation).data, order_payload(order), None
