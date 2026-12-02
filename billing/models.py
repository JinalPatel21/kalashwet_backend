from django.db import models
from core.base import ActiveModel, MoneyField


class TaxInvoice(ActiveModel):
    invoice_number = models.CharField(max_length=80, unique=True, db_index=True)
    order = models.ForeignKey(
        "orders.ManufacturingOrder", null=True, blank=True, on_delete=models.SET_NULL, related_name="invoices"
    )
    order_number = models.CharField(max_length=80, blank=True, default="", db_index=True)
    customer_name = models.CharField(max_length=180, blank=True, default="", db_index=True)
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    customer_gstin = models.CharField(max_length=30, blank=True, default="")
    invoice_date = models.CharField(max_length=20, blank=True, default="", db_index=True)
    subtotal = MoneyField()
    taxable_amount = MoneyField()
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=3)
    gst_amount = MoneyField()
    total_amount = MoneyField()
    paid_amount = MoneyField()
    refunded_amount = MoneyField()
    status = models.CharField(max_length=30, default="UNPAID", db_index=True)
    payment_status = models.CharField(max_length=30, default="UNPAID", db_index=True)
    shipment_status = models.CharField(max_length=40, blank=True, default="")
    tracking_number = models.CharField(max_length=80, blank=True, default="")
    courier = models.CharField(max_length=80, blank=True, default="")
    shipped_at = models.CharField(max_length=40, blank=True, default="")
    delivery_date = models.CharField(max_length=40, blank=True, default="")
    items = models.JSONField(default=list, blank=True)
    payments = models.JSONField(default=list, blank=True)
    refunds = models.JSONField(default=list, blank=True)
    returns = models.JSONField(default=list, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-invoice_date", "-id"]

    def __str__(self):
        return f"Invoice {self.invoice_number}"


class Quotation(ActiveModel):
    quotation_number = models.CharField(max_length=80, unique=True, db_index=True)
    customer_name = models.CharField(max_length=180, blank=True, default="", db_index=True)
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    quotation_date = models.CharField(max_length=20, blank=True, default="")
    status = models.CharField(max_length=30, default="DRAFT", db_index=True)
    converted_order = models.ForeignKey(
        "orders.ManufacturingOrder", null=True, blank=True, on_delete=models.SET_NULL, related_name="source_quotations"
    )
    subtotal = MoneyField()
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=3)
    gst_amount = MoneyField()
    total_amount = MoneyField()
    items = models.JSONField(default=list, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Quotation {self.quotation_number}"
