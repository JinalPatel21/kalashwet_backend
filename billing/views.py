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
        return TaxInvoice.objects.active()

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
