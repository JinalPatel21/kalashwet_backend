from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from billing.models import Quotation, TaxInvoice
from billing.serializers import QuotationSerializer, TaxInvoiceSerializer
from billing.services import apply_invoice_action, convert_quotation, estimate_invoice, find_invoice, find_quotation
from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView


class _LockContext:
    """Read the bill lock date once per request, not once per bill."""

    def get_serializer_context(self):
        from billing.lifecycle import lock_date

        return {**super().get_serializer_context(), "lock_date": lock_date()}


class BillingView(_LockContext, ERPListCreateAPIView):
    erp_module = "billing"
    erp_permission_key = "BILLING"
    serializer_class = TaxInvoiceSerializer

    def get_queryset(self):
        from django.db.models import Q
        # Cancelled bills stay in the list (their numbers are part of the GST series).
        qs = TaxInvoice.objects.filter(Q(is_active=True) | Q(status="CANCELLED"))
        branch = (self.request.query_params.get("branch") or "").strip()
        if branch and branch.upper() != "ALL":
            qs = qs.filter(Q(metadata__branchId=branch) | Q(metadata__branchName__icontains=branch))
        return qs

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invoice = serializer.save()
        return self.respond(self.get_serializer(invoice).data, "Invoice created successfully.", 201)


class InvoiceDetailView(_LockContext, ERPRetrieveUpdateDestroyAPIView):
    erp_module = "billing"
    erp_permission_key = "BILLING"
    serializer_class = TaxInvoiceSerializer

    def get_object(self):
        invoice = find_invoice(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        if not invoice:
            raise NotFound("Invoice not found.")
        return invoice

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        invoice = self.get_object()
        serializer = self.get_serializer(invoice, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Invoice updated successfully.")

    def destroy(self, request, *args, **kwargs):
        from django.db import transaction

        from billing import posting

        from billing.lifecycle import check_delete_allowed

        invoice = self.get_object()
        check_delete_allowed(invoice)
        with transaction.atomic():
            invoice.is_active = False
            invoice.save(update_fields=["is_active", "updated_at"])
            # Its pieces go back to stock and its receipts leave the cashbook.
            posting.sync_sold_stock(invoice)
            posting.remove_receipts(invoice)
            posting.sync_pure_gold_due(invoice)
        return self.respond(message="Invoice deleted.")


class InvoiceActionView(ERPAPIView):
    erp_module = "billing"
    erp_permission_key = "BILLING"
    action = ""

    def post(self, request, pk):
        invoice, error = apply_invoice_action(pk, self.action, request.data)
        if error:
            return self.error(error)
        return self.respond(invoice, "Invoice updated successfully.") if invoice else self.error("Invoice not found.", 404)


class InvoiceCancelView(ERPAPIView):
    """POST /v1/billing/<id>/cancel {reason, refundMode}: cancel a bill, keep its number."""
    erp_module = "billing"
    erp_permission_key = "BILLING"
    action = "cancel"

    def post(self, request, pk):
        from billing.lifecycle import cancel_invoice

        invoice = find_invoice(pk)
        if not invoice:
            return self.error("Invoice not found.", 404)
        invoice = cancel_invoice(invoice, request.data)
        refund = float((invoice.metadata or {}).get("cancelRefund") or 0)
        message = f"Bill {invoice.invoice_number} cancelled."
        if refund:
            message += f" Refund ₹{refund:,.0f} ({invoice.metadata.get('cancelRefundMode')}) recorded."
        return self.respond(TaxInvoiceSerializer(invoice).data, message)


class CustomerDuesView(ERPAPIView):
    """GET /v1/billing/dues: money due per customer.
    POST /v1/billing/dues/remind {key, channel} or {keys: [...]}: payment reminder(s).
    POST /v1/billing/dues/follow-up {key, promiseDate, note}: promised date / note.
    POST /v1/billing/dues/collect {invoiceId, amount, paymentMode, reference}: money received on a due bill."""
    erp_module = "billing"
    erp_permission_key = "BILLING"
    action = None

    def get(self, request):
        from billing.dues import customer_dues

        return self.respond(customer_dues(request.query_params))

    def post(self, request):
        from billing.dues import collect_payment, save_follow_up, send_reminder, send_reminders

        if self.action == "collect":
            result = collect_payment(request.data)
            left = f"Rs.{result['due']:,.2f} still due." if result["due"] > 0.5 else "Bill fully paid."
            return self.respond(result, f"Rs.{result['received']:,.2f} received on {result['invoiceNumber']}. {left}")
        if self.action == "follow-up":
            return self.respond(save_follow_up(request.data), "Follow-up saved.")
        if request.data.get("keys"):
            result = send_reminders(request.data)
            return self.respond(result, f"{result['sent']} sent, {result['prepared']} ready to send, "
                                        f"{result['failed']} could not be sent.")
        result = send_reminder(request.data)
        return self.respond(result, "Reminder sent." if result["sentByApi"] else "Reminder ready: send it from WhatsApp.")


class EstimateView(ERPAPIView):
    erp_module = "billing"
    erp_permission_key = "QUOTATION"

    def post(self, request):
        return self.respond(estimate_invoice(request.data))


class QuotationsView(ERPListCreateAPIView):
    erp_module = "billing"
    erp_permission_key = "QUOTATION"
    serializer_class = QuotationSerializer

    def get_queryset(self):
        return Quotation.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        quotation = serializer.save()
        return self.respond(self.get_serializer(quotation).data, "Quotation saved.", 201)


class QuotationDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "billing"
    erp_permission_key = "QUOTATION"
    serializer_class = QuotationSerializer

    def get_object(self):
        quotation = find_quotation(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        if not quotation:
            raise NotFound("Quotation not found.")
        return quotation

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        quotation = self.get_object()
        serializer = self.get_serializer(quotation, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Quotation updated.")

    def destroy(self, request, *args, **kwargs):
        quotation = self.get_object()
        quotation.is_active = False
        quotation.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Quotation deleted.")


class QuotationConversionView(ERPAPIView):
    erp_module = "billing"
    erp_permission_key = "QUOTATION"
    action = "convert"

    def post(self, request, pk):
        quotation, order, error = convert_quotation(pk, request.data)
        if error:
            return self.error(error, 409)
        if not order:
            return self.error("Quotation not found.", 404)
        # Saved by now: email the customer their order number, advance and estimate.
        from orders.erp_emails import send_order_booked_email
        from orders.utils import find_manufacturing_order, order_payload

        saved_order = find_manufacturing_order(order["id"])
        email_sent, email_note = send_order_booked_email(saved_order)
        order = order_payload(saved_order)
        return Response({
            "success": True,
            "message": f"Order {order['orderNumber']} created from the quotation. {email_note}".strip(),
            "emailSent": email_sent,
            "quotation": quotation,
            "order": order,
            "data": order,
        }, status=201)


class StorefrontToInvoiceView(ERPAPIView):
    erp_module = "billing"
    erp_permission_key = "BILLING"

    def post(self, request, pk):
        from orders.models import Order
        order = Order.objects.filter(pk=int(pk)).first() if str(pk).isdigit() else Order.objects.filter(number=str(pk)).first()
        if not order:
            return self.error("Storefront order not found.", 404)
        if order.status == Order.Status.CANCELLED:
            return self.error("A cancelled storefront order cannot be invoiced.", 409)
        existing = TaxInvoice.objects.active().filter(order_number=order.number).first()
        if existing:
            return self.respond(TaxInvoiceSerializer(existing).data, f"Invoice {existing.invoice_number} already exists.")

        addr = order.shipping_address or {}
        from core.services.settings import tax_value

        hsn_code = tax_value("hsnCode")
        inv_items = [
            {
                "description": it.get("name") or "Jewellery Item",
                "goldPurity": it.get("purity") or "18K",
                "metalColor": it.get("metal") or "Yellow Gold",
                "size": it.get("size") or "",
                "totalAmount": float(it.get("unit_price") or 0) * int(it.get("quantity") or 1),
                "hsnCode": hsn_code,
            }
            for it in (order.items or [])
        ]
        method = str(order.payment_method).lower()
        # Paid only when money was actually received: a verified online
        # payment, or cash collected on delivery. Manual/draft orders and
        # unverified online orders are invoiced as unpaid.
        is_paid = (method == "razorpay" and bool(order.razorpay_payment_id)) or (
            method == "cod" and order.status == Order.Status.DELIVERED
        )
        payload = {
            "orderNumber": order.number,
            "customerName": addr.get("full_name") or addr.get("name") or (order.user.name if order.user else "Online Client"),
            "customerPhone": addr.get("phone") or (order.user.phone if order.user else ""),
            "totalAmount": float(order.total or 0),
            "subtotal": float(order.subtotal or order.total or 0),
            "advancePaid": float(order.total or 0) if is_paid else 0,
            "paymentMode": {"razorpay": "Razorpay Online", "cod": "COD"}.get(method, "Manual"),
            "items": inv_items,
            "customer": {
                "name": addr.get("full_name") or addr.get("name") or "Online Client",
                "phone": addr.get("phone") or "",
                "address": ", ".join(filter(None, [addr.get("line1"), addr.get("city"), addr.get("state"), addr.get("pincode")])),
                "partyType": "B2C",
                "gstin": "URP",
            },
            "sourceStorefrontOrderId": str(order.pk),
        }
        serializer = TaxInvoiceSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        invoice = serializer.save()
        return self.respond(TaxInvoiceSerializer(invoice).data, f"Converted storefront order #{order.number} to Tax Invoice.", 201)
