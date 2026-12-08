from django.db import models
from core.base import ActiveModel, MoneyField, TimeStampedModel, WeightField


class Branch(ActiveModel):
    code = models.CharField(max_length=60, unique=True, db_index=True)
    name = models.CharField(max_length=160, db_index=True)
    branch_type = models.CharField(max_length=40, default="SHOWROOM")
    phone = models.CharField(max_length=30, blank=True, default="")
    address = models.TextField(blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    gstin = models.CharField(max_length=30, blank=True, default="")
    manager_name = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=30, default="ACTIVE", db_index=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class Supplier(ActiveModel):
    name = models.CharField(max_length=180, db_index=True)
    supplier_type = models.CharField(max_length=60, default="GOLD_BULLION")
    phone = models.CharField(max_length=30, blank=True, default="")
    email = models.CharField(max_length=180, blank=True, default="")
    address = models.TextField(blank=True, default="")
    gstin = models.CharField(max_length=30, blank=True, default="")
    balance_due = MoneyField()
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return self.name


class PurchaseOrder(ActiveModel):
    po_number = models.CharField(max_length=80, unique=True, db_index=True)
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="purchase_orders"
    )
    supplier_name = models.CharField(max_length=180, blank=True, default="")
    category = models.CharField(max_length=60, default="JEWELLERY")
    order_date = models.CharField(max_length=20, blank=True, default="")
    expected_date = models.CharField(max_length=20, blank=True, default="")
    total_amount = MoneyField()
    status = models.CharField(max_length=40, default="OPEN", db_index=True)
    items = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.po_number


class PurchaseReceipt(ActiveModel):
    receipt_number = models.CharField(max_length=80, unique=True, db_index=True)
    purchase_order = models.ForeignKey(
        PurchaseOrder, null=True, blank=True, on_delete=models.SET_NULL, related_name="receipts"
    )
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="purchases"
    )
    supplier_name = models.CharField(max_length=180, blank=True, default="")
    category = models.CharField(max_length=40, default="jewellery", db_index=True)
    receipt_date = models.CharField(max_length=20, blank=True, default="", db_index=True)
    total_amount = MoneyField()
    paid_amount = MoneyField()
    payment_mode = models.CharField(max_length=60, blank=True, default="Bank Transfer")
    items = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-receipt_date", "-id"]

    def __str__(self):
        return self.receipt_number


class PurchaseReturn(ActiveModel):
    """Goods sent back to a supplier, with its debit note (GST reversed)."""
    return_number = models.CharField(max_length=80, unique=True, db_index=True)
    debit_note_number = models.CharField(max_length=80, unique=True, db_index=True)
    purchase = models.ForeignKey(
        PurchaseReceipt, null=True, blank=True, on_delete=models.SET_NULL, related_name="purchase_returns"
    )
    receipt_number = models.CharField(max_length=80, blank=True, default="", db_index=True)
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="purchase_returns"
    )
    supplier_name = models.CharField(max_length=180, blank=True, default="")
    return_date = models.CharField(max_length=20, blank=True, default="", db_index=True)
    taxable_amount = MoneyField()
    gst_amount = MoneyField()
    total_amount = MoneyField()
    adjusted_against_due = MoneyField()
    refund_amount = MoneyField()
    refund_mode = models.CharField(max_length=60, blank=True, default="")
    reason = models.CharField(max_length=255, blank=True, default="")
    items = models.JSONField(default=list, blank=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-return_date", "-id"]

    def __str__(self):
        return self.debit_note_number


class SupplierPayment(ActiveModel):
    voucher_no = models.CharField(max_length=80, unique=True, db_index=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name="payments")
    supplier_name = models.CharField(max_length=180, blank=True, default="")
    amount = MoneyField()
    payment_date = models.CharField(max_length=20, blank=True, default="", db_index=True)
    payment_mode = models.CharField(max_length=60, blank=True, default="Bank Transfer")
    reference_number = models.CharField(max_length=120, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-payment_date", "-id"]

    def __str__(self):
        return self.voucher_no


class SalesReturn(ActiveModel):
    return_number = models.CharField(max_length=80, unique=True, db_index=True)
    invoice = models.ForeignKey(
        "billing.TaxInvoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="sales_returns"
    )
    invoice_number = models.CharField(max_length=80, blank=True, default="", db_index=True)
    customer_name = models.CharField(max_length=180, blank=True, default="")
    return_date = models.CharField(max_length=20, blank=True, default="")
    refund_amount = MoneyField()
    qc_status = models.CharField(max_length=40, default="PENDING_QC", db_index=True)
    restock_category = models.CharField(max_length=40, blank=True, default="jewellery")
    restock_item_id = models.CharField(max_length=80, blank=True, default="")
    restocked = models.BooleanField(default=False)
    reason = models.CharField(max_length=255, blank=True, default="")
    items = models.JSONField(default=list, blank=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.return_number


class RepairJob(ActiveModel):
    repair_number = models.CharField(max_length=80, unique=True, db_index=True)
    customer_name = models.CharField(max_length=180, blank=True, default="", db_index=True)
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    item_description = models.CharField(max_length=255, blank=True, default="")
    received_weight_grams = WeightField()
    estimated_cost = MoneyField()
    status = models.CharField(max_length=40, default="RECEIVED", db_index=True)
    received_date = models.CharField(max_length=20, blank=True, default="")
    due_date = models.CharField(max_length=20, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.repair_number


class StockTransfer(ActiveModel):
    transfer_number = models.CharField(max_length=80, unique=True, db_index=True)
    from_branch = models.CharField(max_length=120, blank=True, default="")
    to_branch = models.CharField(max_length=120, blank=True, default="")
    category = models.CharField(max_length=40, default="jewellery")
    item_id = models.CharField(max_length=80, blank=True, default="")
    item_label = models.CharField(max_length=180, blank=True, default="")
    status = models.CharField(max_length=30, default="IN_TRANSIT", db_index=True)
    transfer_date = models.CharField(max_length=20, blank=True, default="")
    received_at = models.CharField(max_length=40, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.transfer_number


class ApprovalMemo(ActiveModel):
    memo_number = models.CharField(max_length=80, unique=True, db_index=True)
    customer_name = models.CharField(max_length=180, blank=True, default="", db_index=True)
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    category = models.CharField(max_length=40, default="jewellery")
    item_id = models.CharField(max_length=80, blank=True, default="")
    item_label = models.CharField(max_length=180, blank=True, default="")
    issue_date = models.CharField(max_length=20, blank=True, default="")
    due_date = models.CharField(max_length=20, blank=True, default="")
    status = models.CharField(max_length=30, default="OPEN", db_index=True)
    closed_at = models.CharField(max_length=40, blank=True, default="")
    items = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.memo_number


class HallmarkingJob(ActiveModel):
    job_number = models.CharField(max_length=80, unique=True, db_index=True)
    center_name = models.CharField(max_length=180, blank=True, default="BIS Hallmarking Centre")
    category = models.CharField(max_length=40, default="jewellery")
    item_id = models.CharField(max_length=80, blank=True, default="")
    item_label = models.CharField(max_length=180, blank=True, default="")
    huid = models.CharField(max_length=60, blank=True, default="")
    hallmark_number = models.CharField(max_length=80, blank=True, default="")
    status = models.CharField(max_length=30, default="SENT", db_index=True)
    sent_date = models.CharField(max_length=20, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.job_number


class EInvoiceRecord(ActiveModel):
    invoice = models.ForeignKey(
        "billing.TaxInvoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="einvoices"
    )
    invoice_number = models.CharField(max_length=80, blank=True, default="", db_index=True)
    irn = models.CharField(max_length=128, blank=True, default="")
    ack_no = models.CharField(max_length=80, blank=True, default="")
    ack_date = models.CharField(max_length=40, blank=True, default="")
    status = models.CharField(max_length=30, default="REGISTERED", db_index=True)
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.invoice_number or f"EInvoice #{self.pk}"


class EWayBillRecord(ActiveModel):
    ewb_number = models.CharField(max_length=80, unique=True, db_index=True)
    invoice_number = models.CharField(max_length=80, blank=True, default="", db_index=True)
    transporter_name = models.CharField(max_length=160, blank=True, default="")
    vehicle_number = models.CharField(max_length=60, blank=True, default="")
    from_place = models.CharField(max_length=120, blank=True, default="")
    to_place = models.CharField(max_length=120, blank=True, default="")
    distance_km = models.IntegerField(default=0)
    status = models.CharField(max_length=30, default="GENERATED", db_index=True)
    valid_upto = models.CharField(max_length=40, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.ewb_number


class LedgerAccount(ActiveModel):
    code = models.CharField(max_length=40, unique=True, db_index=True)
    name = models.CharField(max_length=180, db_index=True)
    account_type = models.CharField(max_length=40, default="ASSET", db_index=True)
    opening_balance = MoneyField()
    is_system = models.BooleanField(default=False)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["code", "id"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class JournalEntry(ActiveModel):
    entry_number = models.CharField(max_length=80, unique=True, db_index=True)
    entry_date = models.CharField(max_length=20, blank=True, default="", db_index=True)
    narration = models.CharField(max_length=300, blank=True, default="")
    source_kind = models.CharField(max_length=40, blank=True, default="")
    source_id = models.CharField(max_length=80, blank=True, default="")
    lines = models.JSONField(default=list, blank=True)
    total_debit = MoneyField()
    total_credit = MoneyField()
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-entry_date", "-id"]

    def __str__(self):
        return self.entry_number


class BankStatementLine(ActiveModel):
    statement_date = models.CharField(max_length=20, blank=True, default="", db_index=True)
    bank_account = models.CharField(max_length=120, blank=True, default="Primary Current Account")
    reference = models.CharField(max_length=120, blank=True, default="")
    description = models.CharField(max_length=300, blank=True, default="")
    debit = MoneyField()
    credit = MoneyField()
    matched = models.BooleanField(default=False, db_index=True)
    matched_source_kind = models.CharField(max_length=40, blank=True, default="")
    matched_source_id = models.CharField(max_length=80, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-statement_date", "-id"]

    def __str__(self):
        return f"{self.statement_date} {self.reference or self.description}"


class InsurancePolicy(ActiveModel):
    policy_number = models.CharField(max_length=80, unique=True, db_index=True)
    insurer = models.CharField(max_length=180)
    policy_type = models.CharField(max_length=40, default="JEWELLERS_BLOCK")  # JEWELLERS_BLOCK | TRANSIT | VAULT_ALL_RISK
    sum_insured = MoneyField()
    premium_amount = MoneyField()
    valid_from = models.CharField(max_length=20, blank=True, default="")
    valid_to = models.CharField(max_length=20, blank=True, default="")
    branch_or_vault = models.CharField(max_length=120, blank=True, default="Main Safe Vault")
    status = models.CharField(max_length=30, default="ACTIVE", db_index=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-id"]


class ExhibitionEvent(ActiveModel):
    event_code = models.CharField(max_length=60, unique=True, db_index=True)
    title = models.CharField(max_length=180)
    city = models.CharField(max_length=100, blank=True, default="")
    venue = models.CharField(max_length=180, blank=True, default="")
    start_date = models.CharField(max_length=20, blank=True, default="")
    end_date = models.CharField(max_length=20, blank=True, default="")
    memo_numbers = models.JSONField(default=list, blank=True)
    total_stock_value = MoneyField()
    sold_amount = MoneyField()
    expenses_amount = MoneyField()
    status = models.CharField(max_length=30, default="PLANNED", db_index=True)  # PLANNED | LIVE | SETTLED
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-id"]


class TDSEntry(ActiveModel):
    entry_number = models.CharField(max_length=80, unique=True, db_index=True)
    deduction_date = models.CharField(max_length=20, db_index=True)
    section_code = models.CharField(max_length=30, default="194C")  # 194C | 194H | 194J | 206C(1H)
    party_name = models.CharField(max_length=180)
    party_pan = models.CharField(max_length=20, blank=True, default="")
    gross_amount = MoneyField()
    tax_rate_pct = models.DecimalField(max_digits=5, decimal_places=2, default=1.0)
    tax_deducted_amount = MoneyField()
    challan_number = models.CharField(max_length=80, blank=True, default="")
    status = models.CharField(max_length=30, default="DEDUCTED", db_index=True)  # DEDUCTED | DEPOSITED
    notes = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-id"]


class PostedFinanceSource(TimeStampedModel):
    source_kind = models.CharField(max_length=40, db_index=True)
    source_id = models.CharField(max_length=80, db_index=True)
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.SET_NULL, related_name="posted_sources"
    )

    class Meta:
        unique_together = (("source_kind", "source_id"),)

    def __str__(self):
        return f"{self.source_kind}:{self.source_id}"


class SupplierRateBooking(ActiveModel):
    """Gold booked by phone with a supplier at the rate of that moment
    ("bhav booking"). Several bookings are collected together later and
    received as one purchase bill."""

    class Status(models.TextChoices):
        BOOKED = "BOOKED", "Booked"
        COLLECTED = "COLLECTED", "Collected"
        CANCELLED = "CANCELLED", "Cancelled"

    booking_number = models.CharField(max_length=80, unique=True, db_index=True)
    supplier = models.ForeignKey(Supplier, null=True, blank=True, on_delete=models.SET_NULL, related_name="rate_bookings")
    supplier_name = models.CharField(max_length=180, blank=True, default="")
    metal_type = models.CharField(max_length=120, blank=True, default="24K Fine Gold")
    purity_percentage = models.DecimalField(max_digits=6, decimal_places=2, default=99.9)
    weight_grams = WeightField()
    rate_per_gram = MoneyField()
    amount = MoneyField()
    booked_at = models.DateTimeField(db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.BOOKED, db_index=True)
    purchase = models.ForeignKey(PurchaseReceipt, null=True, blank=True, on_delete=models.SET_NULL, related_name="rate_bookings")
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-booked_at", "-id"]

    def __str__(self):
        return self.booking_number
