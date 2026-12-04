from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from billing.models import Quotation, TaxInvoice
from billing.serializers import QuotationSerializer, TaxInvoiceSerializer
from billing.services import apply_invoice_action, convert_quotation, estimate_invoice, find_invoice, find_quotation
from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView


class BillingView(ERPListCreateAPIView):
    erp_module = "billing"
    erp_permission_key = "BILLING"
    serializer_class = TaxInvoiceSerializer

    def get_queryset(self):
        from django.db.models import Q
        qs = TaxInvoice.objects.active()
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


class InvoiceDetailView(ERPRetrieveUpdateDestroyAPIView):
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
        invoice = self.get_object()
        invoice.is_active = False
        invoice.save(update_fields=["is_active", "updated_at"])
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
        return Response({
            "success": True,
            "message": "Quotation converted to manufacturing order.",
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
        inv_items = [
            {
                "description": it.get("name") or "Jewellery Item",
                "goldPurity": it.get("purity") or "18K",
                "metalColor": it.get("metal") or "Yellow Gold",
                "size": it.get("size") or "",
                "totalAmount": float(it.get("unit_price") or 0) * int(it.get("quantity") or 1),
                "hsnCode": "7113",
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
