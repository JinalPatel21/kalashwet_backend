from django.db import models
from core.base import ActiveModel, MoneyField, TimeStampedModel, WeightField


class JewelleryStock(ActiveModel):
    sku = models.CharField(max_length=120, db_index=True, blank=True, default="")
    tag_number = models.CharField(max_length=120, db_index=True, blank=True, default="")
    barcode = models.CharField(max_length=120, db_index=True, blank=True, default="")
    title = models.CharField(max_length=255, blank=True, default="Jewellery Item")
    category = models.CharField(max_length=80, db_index=True, blank=True, default="Rings")
    gold_purity = models.CharField(max_length=20, blank=True, default="18K")
    gross_weight_grams = WeightField()
    net_weight_grams = WeightField()
    diamond_carats = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    diamond_pieces = models.PositiveIntegerField(default=0)
    cost_price = MoneyField()
    selling_price = MoneyField()
    hallmark_number = models.CharField(max_length=80, blank=True, default="")
    huid = models.CharField(max_length=60, blank=True, default="")
    location = models.CharField(max_length=120, blank=True, default="Main Safe Vault")
    status = models.CharField(max_length=40, default="IN_STOCK", db_index=True)
    pending_transfer_id = models.CharField(max_length=80, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.sku or self.tag_number or self.title


class BullionStock(ActiveModel):
    batch_number = models.CharField(max_length=120, db_index=True, blank=True, default="")
    barcode = models.CharField(max_length=120, db_index=True, blank=True, default="")
    metal_type = models.CharField(max_length=120, blank=True, default="24K Gold Bullion")
    # GOLD or SILVER (core.metals); bars saved before silver existed are gold.
    metal = models.CharField(max_length=10, default="GOLD", db_index=True)
    purity_percentage = models.DecimalField(max_digits=6, decimal_places=2, default=99.9)
    weight_grams = WeightField()
    fine_weight_grams = WeightField()
    rate_per_gram = MoneyField()
    total_purchase_cost = MoneyField()
    entry_type = models.CharField(max_length=60, blank=True, default="")
    supplier_name = models.CharField(max_length=160, blank=True, default="")
    voucher_number = models.CharField(max_length=80, db_index=True, blank=True, default="")
    location = models.CharField(max_length=120, blank=True, default="Main Safe Vault")
    status = models.CharField(max_length=40, default="IN_STOCK", db_index=True)
    pending_transfer_id = models.CharField(max_length=80, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.batch_number or f"Bullion #{self.pk}"


class DiamondLot(ActiveModel):
    lot_number = models.CharField(max_length=120, db_index=True, blank=True, default="")
    barcode = models.CharField(max_length=120, db_index=True, blank=True, default="")
    classification = models.CharField(max_length=80, blank=True, default="Lab Grown CVD")
    shape = models.CharField(max_length=60, blank=True, default="Round")
    color = models.CharField(max_length=40, blank=True, default="")
    clarity = models.CharField(max_length=40, blank=True, default="")
    sieve_size = models.CharField(max_length=40, blank=True, default="")
    total_carats = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    available_carats = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    total_pieces = models.PositiveIntegerField(default=0)
    available_pieces = models.PositiveIntegerField(default=0)
    rate_per_carat = MoneyField()
    supplier_name = models.CharField(max_length=160, blank=True, default="")
    voucher_number = models.CharField(max_length=80, db_index=True, blank=True, default="")
    location = models.CharField(max_length=120, blank=True, default="Diamond Safe")
    status = models.CharField(max_length=40, default="IN_STOCK", db_index=True)
    pending_transfer_id = models.CharField(max_length=80, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.lot_number or f"Lot #{self.pk}"


class StockMovement(TimeStampedModel):
    category = models.CharField(max_length=30, db_index=True)
    item_id = models.CharField(max_length=80, db_index=True)
    sku_or_lot = models.CharField(max_length=120, blank=True, default="")
    movement_type = models.CharField(max_length=40, default="ADJUSTMENT")
    weight_delta = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    carats_delta = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    reference_number = models.CharField(max_length=80, blank=True, default="")
    note = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]


class InventoryCountSession(ActiveModel):
    session_code = models.CharField(max_length=80, unique=True)
    status = models.CharField(max_length=24, default="active", db_index=True)
    counted_items = models.JSONField(default=list, blank=True)
    scans = models.JSONField(default=list, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.session_code} ({self.status})"


class DiamondCertificate(ActiveModel):
    cert_number = models.CharField(max_length=80, unique=True, db_index=True)
    lab = models.CharField(max_length=30, default="IGI", db_index=True)
    stone_type = models.CharField(max_length=60, default="Lab-Grown Diamond")
    shape = models.CharField(max_length=60, default="Round Brilliant")
    carat = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    color = models.CharField(max_length=20, blank=True, default="")
    clarity = models.CharField(max_length=20, blank=True, default="")
    cut_grade = models.CharField(max_length=30, blank=True, default="Excellent")
    polish = models.CharField(max_length=30, blank=True, default="Excellent")
    symmetry = models.CharField(max_length=30, blank=True, default="Excellent")
    fluorescence = models.CharField(max_length=30, blank=True, default="None")
    laser_inscription = models.CharField(max_length=120, blank=True, default="")
    rap_price_usd = MoneyField()
    discount_pct = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    final_price_inr = MoneyField()
    diamond_lot_id = models.CharField(max_length=80, blank=True, default="")
    jewellery_sku = models.CharField(max_length=120, blank=True, default="")
    cert_url = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(max_length=30, default="IN_STOCK", db_index=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-id"]


class StoneAssortmentLog(ActiveModel):
    assortment_number = models.CharField(max_length=80, unique=True, db_index=True)
    assortment_date = models.CharField(max_length=20, db_index=True)
    action_type = models.CharField(max_length=30, default="SPLIT_PARCEL")  # SPLIT_PARCEL | MERGE_PACKETS | SIEVE_SORT
    source_lot = models.ForeignKey(DiamondLot, on_delete=models.PROTECT, related_name="source_assortments")
    target_lot = models.ForeignKey(DiamondLot, null=True, blank=True, on_delete=models.SET_NULL, related_name="target_assortments")
    source_carats = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    source_pieces = models.PositiveIntegerField(default=0)
    output_carats = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    output_pieces = models.PositiveIntegerField(default=0)
    loss_carats = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    notes = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-id"]


# ---- stock codes: keep the server's number counters past every saved code ----
from django.db.models.signals import post_save  # noqa: E402
from django.dispatch import receiver  # noqa: E402

_CODE_FIELDS = {"JewelleryStock": ("sku", "tag_number"), "BullionStock": ("batch_number",), "DiamondLot": ("lot_number",)}


@receiver(post_save, sender=JewelleryStock)
@receiver(post_save, sender=BullionStock)
@receiver(post_save, sender=DiamondLot)
def _note_stock_codes(sender, instance, **kwargs):
    from core.services.sequences import note_used_code

    for field in _CODE_FIELDS.get(sender.__name__, ()):
        note_used_code(getattr(instance, field, ""))
