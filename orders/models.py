from django.conf import settings
from django.db import models
from core.base import ActiveModel, MoneyField
from user.models import TimeStampedModel


class Order(TimeStampedModel):
    class Source(models.TextChoices):
        ONLINE_STORE = 'online_store', 'Online store'
        DRAFT_ORDER = 'draft_order', 'Draft order'

    class Status(models.TextChoices):
        PENDING_PAYMENT = 'pending_payment', 'Pending Payment'
        CONFIRMED = 'confirmed', 'Confirmed'
        SHIPPED = 'shipped', 'Shipped'
        DELIVERED = 'delivered', 'Delivered'
        CANCELLED = 'cancelled', 'Cancelled'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders'
    )
    number = models.CharField(max_length=50, unique=True)
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.PENDING_PAYMENT)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.ONLINE_STORE)
    status_history = models.JSONField(default=list, blank=True)
    items = models.JSONField(default=list)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    coupon_code = models.CharField(max_length=30, blank=True, default='')
    shipping = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_address = models.JSONField(default=dict)
    payment_method = models.CharField(max_length=20, default='razorpay')
    razorpay_order_id = models.CharField(max_length=100, blank=True, default='')
    razorpay_payment_id = models.CharField(max_length=100, blank=True, default='')

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Order #{self.number} ({self.status})'


class ManufacturingOrder(ActiveModel):
    """Manufacturing/ERP order, normalized for PostgreSQL."""
    order_number = models.CharField(max_length=80, unique=True, db_index=True)
    status = models.CharField(max_length=40, default='BOOKED', db_index=True)
    order_date = models.CharField(max_length=20, blank=True, default='', db_index=True)
    customer_name = models.CharField(max_length=180, blank=True, default='', db_index=True)
    customer_phone = models.CharField(max_length=30, blank=True, default='')
    customer_email = models.EmailField(blank=True, default='')
    design_number = models.CharField(max_length=80, blank=True, default='')
    title = models.CharField(max_length=200, blank=True, default='')
    purity = models.CharField(max_length=20, blank=True, default='18K')
    subtotal = MoneyField()
    discount = MoneyField()
    total_amount = MoneyField()
    paid_amount = MoneyField()
    balance_due = MoneyField()
    old_gold_adjustment = MoneyField()
    cost_amount = MoneyField()
    items = models.JSONField(default=list, blank=True)
    payments = models.JSONField(default=list, blank=True)
    workflow = models.JSONField(default=dict, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Manufacturing Order #{self.order_number} ({self.status})'


class JobCard(ActiveModel):
    """Factory job card linked to a ManufacturingOrder."""
    job_card_number = models.CharField(max_length=80, unique=True, db_index=True)
    order = models.ForeignKey(
        ManufacturingOrder, null=True, blank=True, on_delete=models.SET_NULL, related_name='job_cards'
    )
    order_number = models.CharField(max_length=80, blank=True, default='', db_index=True)
    status = models.CharField(max_length=40, default='BOOKED', db_index=True)
    current_stage_index = models.PositiveIntegerField(default=0)
    stages = models.JSONField(default=list, blank=True)
    issued_at = models.CharField(max_length=40, blank=True, default='')
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'JobCard #{self.job_card_number} ({self.status})'


class CastingTree(ActiveModel):
    tree_number = models.CharField(max_length=80, unique=True, db_index=True)
    cast_date = models.CharField(max_length=20, db_index=True)
    karigar_name = models.CharField(max_length=160, blank=True, default='')
    purity = models.CharField(max_length=20, default='18K')
    wax_tree_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    gold_issued_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    casted_tree_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    pieces_recovered_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    sprue_scrap_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    casting_loss_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    order_numbers = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=30, default='WAXING', db_index=True)  # WAXING | INVESTED | CASTED | SEPARATED
    notes = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-id']

    def __str__(self):
        return self.tree_number


class WorkshopRecoveryEntry(ActiveModel):
    recovery_number = models.CharField(max_length=80, unique=True, db_index=True)
    recovery_date = models.CharField(max_length=20, db_index=True)
    karigar_name = models.CharField(max_length=160, blank=True, default='')
    recovery_type = models.CharField(max_length=40, default='FILING_GHAT')  # FILING_GHAT | POLISHING_DUST | SPRUE_BUTTON
    gross_dust_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    fine_gold_recovered_grams = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    notes = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-id']

    def __str__(self):
        return self.recovery_number
