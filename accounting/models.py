from django.db import models
from core.base import ActiveModel, MoneyField, TimeStampedModel, WeightField


class Expense(ActiveModel):
    title = models.CharField(max_length=180, db_index=True, default="General Office Expense")
    category = models.CharField(max_length=80, db_index=True, default="Petty Cash")
    amount = MoneyField()
    expense_date = models.DateField(db_index=True)
    payment_mode = models.CharField(max_length=60, blank=True, default="Cash")
    paid_to = models.CharField(max_length=180, blank=True, default="Vendor")
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-expense_date", "-created_at"]

    def __str__(self):
        return f"{self.title} ({self.amount})"


class BusinessLoan(ActiveModel):
    bank_or_lender = models.CharField(max_length=180, default="Bank Loan")
    loan_type = models.CharField(max_length=120, default="Machinery / Business Loan")
    total_principal = MoneyField()
    interest_rate_percent = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    tenure_months = models.PositiveIntegerField(default=12)
    monthly_emi_amount = MoneyField()
    emis_paid_count = models.PositiveIntegerField(default=0)
    remaining_emis = models.PositiveIntegerField(default=12)
    outstanding_principal = MoneyField()
    next_due_date = models.CharField(max_length=20, blank=True, default="")
    status = models.CharField(max_length=30, default="ACTIVE", db_index=True)
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.bank_or_lender} ({self.outstanding_principal})"


class OldGoldVoucher(ActiveModel):
    voucher_number = models.CharField(max_length=80, unique=True, db_index=True)
    voucher_date = models.CharField(max_length=20, db_index=True)
    customer_name = models.CharField(max_length=180, default="Walk-in Client")
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    customer_city = models.CharField(max_length=100, blank=True, default="India")
    customer_address = models.TextField(blank=True, default="")
    items = models.JSONField(default=list, blank=True)
    total_gross_weight = WeightField()
    total_net_weight = WeightField()
    total_fine_gold = WeightField()
    total_valuation_amount = MoneyField()
    settlement_type = models.CharField(max_length=40, default="ORDER_ADJUSTMENT")
    related_order_number = models.CharField(max_length=80, blank=True, default="", db_index=True)
    stock_disposition = models.CharField(max_length=40, default="ADD_TO_BULLION_VAULT")
    payment_mode = models.CharField(max_length=60, blank=True, default="Cash")
    payment_ref = models.CharField(max_length=120, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    # GOLD or SILVER: old silver (payal, utensils) is bought at the silver rate.
    metal = models.CharField(max_length=10, default="GOLD", db_index=True)

    class Meta:
        ordering = ["-voucher_date", "-id"]

    def __str__(self):
        return self.voucher_number


class PartnerConfig(TimeStampedModel):
    partner_key = models.CharField(max_length=30, unique=True)  # partner1 | partner2
    partner_id = models.CharField(max_length=30)
    name = models.CharField(max_length=160)
    phone = models.CharField(max_length=30, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"{self.partner_key}: {self.name}"


class PartnerTransaction(ActiveModel):
    partner_id = models.CharField(max_length=30, db_index=True)
    partner_name = models.CharField(max_length=180, blank=True, default="")
    tx_type = models.CharField(max_length=40, db_index=True)
    amount = MoneyField()
    tx_date = models.CharField(max_length=20, db_index=True)
    status = models.CharField(max_length=30, default="HELD", db_index=True)
    description = models.CharField(max_length=300, blank=True, default="")
    transfer_reference = models.CharField(max_length=120, blank=True, default="")
    transferred_at = models.DateTimeField(null=True, blank=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-tx_date", "-id"]

    def __str__(self):
        return f"{self.partner_name} - {self.tx_type} ({self.amount})"


class RefiningBatch(ActiveModel):
    batch_number = models.CharField(max_length=80, unique=True, db_index=True)
    batch_date = models.CharField(max_length=20, db_index=True)
    refinery_name = models.CharField(max_length=180, default="Internal Tunch & Refinery")
    source_voucher_ids = models.JSONField(default=list, blank=True)
    workshop_dust_grams = WeightField()
    gross_input_grams = WeightField()
    expected_fine_grams = WeightField()
    returned_fine_grams = WeightField()
    assay_purity_pct = models.DecimalField(max_digits=6, decimal_places=2, default=99.9)
    melting_loss_grams = WeightField()
    refining_charges = MoneyField()
    status = models.CharField(max_length=30, default="AT_REFINERY", db_index=True)  # AT_REFINERY | ASSAYED | INWARDED
    bullion_batch_number = models.CharField(max_length=80, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    metal = models.CharField(max_length=10, default="GOLD", db_index=True)  # GOLD / SILVER

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.batch_number
