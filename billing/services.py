from datetime import date
from decimal import Decimal
from django.db import transaction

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
    qs = TaxInvoice.objects.active()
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
        amount = number(body.get("amount", body.get("refundAmount")))
        refundable = float(invoice.total_amount) - float(invoice.refunded_amount or 0)
        if amount <= 0 or amount > refundable + 0.005:
            return None, f"Refund amount must be positive and cannot exceed the remaining refundable amount (₹{max(0.0, refundable):,.2f})."
        refunds = list(invoice.refunds or [])
        refunds.append({
            "id": make_code("refund"),
            "amount": amount,
            "date": date.today().isoformat(),
            "mode": body.get("paymentMode") or body.get("mode"),
            "reason": body.get("reason"),
        })
        invoice.refunds = refunds
        invoice.refunded_amount = Decimal(str(float(invoice.refunded_amount) + amount))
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
    order = save_manufacturing_order({
        **q_data,
        **body,
        "orderNumber": body.get("orderNumber") or make_code("KS-ORD"),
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
