from django.db import models
from core.base import ActiveModel, MoneyField, WeightField


class PartyAccount(ActiveModel):
    class PartyType(models.TextChoices):
        KARIGAR = "KARIGAR", "Karigar"
        MANUFACTURER_KARIGAR = "MANUFACTURER_KARIGAR", "Manufacturer Karigar"
        CUSTOMER = "CUSTOMER", "Customer"
        BULLION_SUPPLIER = "BULLION_SUPPLIER", "Bullion Supplier"
        DIAMOND_SUPPLIER = "DIAMOND_SUPPLIER", "Diamond Supplier"
        STAFF = "STAFF", "Staff"
        PARTNER = "PARTNER", "Partner"

    name = models.CharField(max_length=180, db_index=True)
    firm_name = models.CharField(max_length=180, blank=True, default="")
    party_type = models.CharField(max_length=40, default=PartyType.KARIGAR, db_index=True)
    phone = models.CharField(max_length=30, blank=True, default="")
    address = models.TextField(blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    gstin = models.CharField(max_length=30, blank=True, default="")
    making_rate_per_gram = MoneyField()
    setting_rate_per_stone = MoneyField()
    gold_purities = models.JSONField(default=list, blank=True)
    opening_gold_balance_grams = WeightField()
    opening_diamond_balance_cts = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    opening_diamond_balance_pcs = models.IntegerField(default=0)
    opening_ledger_balance_cash = MoneyField()
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-updated_at", "-created_at"]

    def __str__(self):
        return f"{self.name} ({self.party_type})"


class PartyLedgerEntry(ActiveModel):
    class TxType(models.TextChoices):
        CREDIT = "CREDIT", "Credit"
        DEBIT = "DEBIT", "Debit"

    voucher_no = models.CharField(max_length=80, db_index=True)
    party = models.ForeignKey(PartyAccount, null=True, blank=True, on_delete=models.SET_NULL, related_name="ledger_entries")
    party_name = models.CharField(max_length=180, db_index=True, default="General Account")
    party_type = models.CharField(max_length=40, db_index=True, default="CUSTOMER")
    entry_date = models.CharField(max_length=20, db_index=True)
    category = models.CharField(max_length=60, db_index=True, default="")
    transaction_type = models.CharField(max_length=10, choices=TxType.choices, default=TxType.CREDIT, db_index=True)
    amount = MoneyField()
    gold_weight_grams = WeightField()
    net_weight_grams = WeightField()
    finished_weight_grams = WeightField()
    scrap_weight_grams = WeightField()
    gold_loss_grams = WeightField()
    diamond_carats = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    diamond_pieces = models.IntegerField(default=0)
    payment_mode = models.CharField(max_length=60, blank=True, default="Cash")
    gold_purity = models.CharField(max_length=20, blank=True, default="")
    # Metal of gold_weight_grams: GOLD or SILVER (core.metals). Older rows are gold.
    metal = models.CharField(max_length=10, default="GOLD", db_index=True)
    job_card_number = models.CharField(max_length=80, blank=True, default="")
    design_number = models.CharField(max_length=80, blank=True, default="")
    order_id = models.CharField(max_length=80, blank=True, default="")
    lot_id = models.CharField(max_length=80, blank=True, default="")
    bhav_rate_per_gram = MoneyField()
    making_gold_grams = WeightField()
    making_rate_per_gram = MoneyField()
    making_amount = MoneyField()
    setting_stone_count = models.IntegerField(default=0)
    setting_rate_per_stone = MoneyField()
    setting_amount = MoneyField()
    cad_laser_charges = MoneyField()
    description = models.CharField(max_length=300, blank=True, default="Ledger entry")
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-entry_date", "-id"]

    def __str__(self):
        return f"{self.voucher_no} - {self.party_name}"


class UpadEntry(ActiveModel):
    voucher_no = models.CharField(max_length=80, unique=True)
    person_name = models.CharField(max_length=180, db_index=True)
    person_type = models.CharField(max_length=30, blank=True, default="PARTNER")
    upad_type = models.CharField(max_length=40, db_index=True, default="PARTNER_DRAWINGS")
    entry_date = models.CharField(max_length=20, db_index=True)
    amount = MoneyField()
    payment_mode = models.CharField(max_length=60, blank=True, default="Cash")
    purpose = models.CharField(max_length=255, blank=True, default="Personal Upad / Household Withdrawal")
    notes = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, default="ACTIVE", db_index=True)
    settled_at = models.DateTimeField(null=True, blank=True)
    partner_transaction_id = models.CharField(max_length=80, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-entry_date", "-id"]

    def __str__(self):
        return f"{self.voucher_no} - {self.person_name}"
