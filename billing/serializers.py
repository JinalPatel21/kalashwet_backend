from datetime import date
from decimal import Decimal
from time import time
from rest_framework import serializers

from billing.models import Quotation, TaxInvoice
from core.base import make_code


def _num(val):
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0


class TaxInvoiceSerializer(serializers.ModelSerializer):
    invoiceNumber = serializers.CharField(source="invoice_number", required=False)
    orderId = serializers.SerializerMethodField()
    orderNumber = serializers.CharField(source="order_number", required=False, allow_blank=True)
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True)
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True)
    customerGstin = serializers.CharField(source="customer_gstin", required=False, allow_blank=True)
    date = serializers.CharField(source="invoice_date", required=False, allow_blank=True)
    taxableAmount = serializers.DecimalField(source="taxable_amount", max_digits=14, decimal_places=2, required=False)
    gstRate = serializers.DecimalField(source="gst_rate", max_digits=5, decimal_places=2, required=False)
    gstAmount = serializers.DecimalField(source="gst_amount", max_digits=14, decimal_places=2, required=False)
    totalAmount = serializers.DecimalField(source="total_amount", max_digits=14, decimal_places=2, required=False)
    paidAmount = serializers.DecimalField(source="paid_amount", max_digits=14, decimal_places=2, required=False)
    refundedAmount = serializers.DecimalField(source="refunded_amount", max_digits=14, decimal_places=2, required=False)
    paymentStatus = serializers.CharField(source="payment_status", required=False)
    shipmentStatus = serializers.CharField(source="shipment_status", required=False, allow_blank=True)
    trackingNumber = serializers.CharField(source="tracking_number", required=False, allow_blank=True)
    shippedAt = serializers.CharField(source="shipped_at", required=False, allow_blank=True)
    deliveryDate = serializers.CharField(source="delivery_date", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = TaxInvoice
        fields = [
            "id", "invoiceNumber", "orderId", "orderNumber", "customerName", "customerPhone",
            "customerGstin", "date", "subtotal", "taxableAmount", "gstRate", "gstAmount",
            "totalAmount", "paidAmount", "refundedAmount", "status", "paymentStatus",
            "shipmentStatus", "trackingNumber", "courier", "shippedAt", "deliveryDate",
            "items", "payments", "refunds", "returns", "createdAt",
        ]

    def get_orderId(self, obj):
        return str(obj.order_id) if obj.order_id else None

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        if "finalAmount" in raw and "totalAmount" not in raw:
            raw["totalAmount"] = raw["finalAmount"]
        if "billNo" in raw and "invoiceNumber" not in raw:
            raw["invoiceNumber"] = raw["billNo"]
        total = _num(raw.get("totalAmount", 0))
        if total < 0:
            raise serializers.ValidationError({"totalAmount": "Invoice total cannot be negative."})
        raw["totalAmount"] = Decimal(str(total))
        order_id = raw.pop("orderId", None)
        known = set(self.Meta.fields) - {"id", "orderId", "createdAt"}
        metadata = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if order_id and str(order_id).isdigit():
            from orders.models import ManufacturingOrder
            order = ManufacturingOrder.objects.active().filter(pk=int(order_id)).first()
            if order:
                validated["order"] = order
        if metadata:
            validated["metadata"] = metadata
        return validated

    def create(self, validated_data):
        validated_data.setdefault("invoice_number", f"INV-KW-{date.today():%Y%m%d}-{int(time()) % 10000:04d}")
        validated_data.setdefault("invoice_date", date.today().isoformat())
        validated_data.setdefault("status", "UNPAID")
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["metadata"] = {**(instance.metadata or {}), **(validated_data.pop("metadata", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("subtotal", "taxableAmount", "gstRate", "gstAmount", "totalAmount", "paidAmount", "refundedAmount"):
            data[k] = float(data[k] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.metadata or {}), **data}


class QuotationSerializer(serializers.ModelSerializer):
    quotationNumber = serializers.CharField(source="quotation_number", required=False)
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True)
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True)
    date = serializers.CharField(source="quotation_date", required=False, allow_blank=True)
    convertedOrderId = serializers.SerializerMethodField()
    gstRate = serializers.DecimalField(source="gst_rate", max_digits=5, decimal_places=2, required=False)
    gstAmount = serializers.DecimalField(source="gst_amount", max_digits=14, decimal_places=2, required=False)
    totalAmount = serializers.DecimalField(source="total_amount", max_digits=14, decimal_places=2, required=False)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = Quotation
        fields = [
            "id", "quotationNumber", "customerName", "customerPhone", "date",
            "status", "convertedOrderId", "subtotal", "gstRate", "gstAmount",
            "totalAmount", "items", "createdAt",
        ]

    def get_convertedOrderId(self, obj):
        return str(obj.converted_order_id) if obj.converted_order_id else None

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        if "quoteRef" in raw and "quotationNumber" not in raw:
            raw["quotationNumber"] = raw["quoteRef"]
        known = set(self.Meta.fields) - {"id", "convertedOrderId", "createdAt"}
        metadata = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if metadata:
            validated["metadata"] = metadata
        return validated

    def create(self, validated_data):
        validated_data.setdefault("quotation_number", make_code("QTN"))
        validated_data.setdefault("quotation_date", date.today().isoformat())
        validated_data.setdefault("status", "DRAFT")
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["metadata"] = {**(instance.metadata or {}), **(validated_data.pop("metadata", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("subtotal", "gstRate", "gstAmount", "totalAmount"):
            data[k] = float(data[k] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.metadata or {}), **data}
