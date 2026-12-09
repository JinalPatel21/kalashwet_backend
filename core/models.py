from django.db import models
from core.base import MoneyField, TimeStampedModel


class ERPRole(TimeStampedModel):
    key = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    rank = models.PositiveIntegerField(default=10)
    permissions = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-rank", "name"]

    def __str__(self):
        return f"{self.name} ({self.key})"


class ERPRoleAssignment(TimeStampedModel):
    email = models.EmailField(unique=True)
    role = models.ForeignKey(ERPRole, on_delete=models.CASCADE, related_name="assignments")

    class Meta:
        ordering = ["email"]

    def __str__(self):
        return f"{self.email} -> {self.role.key}"


class ERPSettings(TimeStampedModel):
    key = models.CharField(max_length=40, unique=True, default="default")
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=3)
    data = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"ERP Settings ({self.key})"


class LiveMetalRate(TimeStampedModel):
    key = models.CharField(max_length=40, unique=True, default="default")
    gold_24k = MoneyField()
    gold_22k = MoneyField()
    gold_18k = MoneyField()
    gold_14k = MoneyField()
    gold_10k = MoneyField()
    silver = MoneyField()
    moissanite_per_carat = MoneyField()
    lab_grown_per_carat = MoneyField()
    natural_diamond_per_carat = MoneyField()
    extra_rates = models.JSONField(default=dict, blank=True)
    source = models.CharField(max_length=80, blank=True, default="manual")
    source_row = models.CharField(max_length=300, blank=True, default="")
    provider_rates = models.JSONField(default=dict, blank=True)
    last_updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Live Rates ({self.gold_24k}/g 24K)"


class SystemBackupSnapshot(TimeStampedModel):
    kind = models.CharField(max_length=40, default="manual")
    format_version = models.CharField(max_length=60, default="kalashwet-erp-backup-v2")
    snapshot = models.JSONField(default=dict)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Backup ({self.kind}) @ {self.created_at}"


class DocumentSequence(TimeStampedModel):
    """Gap-free counter per key (e.g. an invoice prefix or an order-number day).

    Rows are locked with SELECT ... FOR UPDATE while a number is issued, so two
    concurrent requests can never receive the same value.
    """
    key = models.CharField(max_length=120, unique=True)
    last_value = models.PositiveBigIntegerField(default=0)

    def __str__(self):
        return f"{self.key}: {self.last_value}"


class ActivityLog(models.Model):
    """Who changed what: one row per save / edit / delete sent to the ERP API.

    Written by kalashwet_backend.middleware.ActivityLogMiddleware; passwords,
    tokens and PINs are blanked out of the saved request body.
    """
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    user_name = models.CharField(max_length=150, blank=True, default="", db_index=True)
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=300, db_index=True)
    status_code = models.PositiveSmallIntegerField(default=0)
    body = models.JSONField(default=dict, blank=True)
    ip = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["-id"]
