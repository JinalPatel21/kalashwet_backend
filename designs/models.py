from django.db import models
from core.base import ActiveModel


class Design(ActiveModel):
    design_number = models.CharField(max_length=80, unique=True, db_index=True)
    title = models.CharField(max_length=180, default="Untitled Design")
    category = models.CharField(max_length=80, db_index=True, default="Rings")
    description = models.TextField(blank=True, default="")
    image_url = models.CharField(max_length=500, blank=True, default="")
    files = models.JSONField(default=dict, blank=True)
    cad_rhino_file = models.JSONField(default=dict, blank=True)
    cad_stl_file = models.JSONField(default=dict, blank=True)
    video_file = models.JSONField(default=dict, blank=True)
    metal_variants = models.JSONField(default=list, blank=True)
    diamonds = models.JSONField(default=list, blank=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-updated_at", "-created_at"]

    def __str__(self):
        return f"{self.design_number} - {self.title}"


class CustomDesignRequest(ActiveModel):
    customer_name = models.CharField(max_length=160, blank=True, default="")
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    customer_email = models.EmailField(blank=True, default="")
    category = models.CharField(max_length=80, blank=True, default="Custom")
    metal_purity = models.CharField(max_length=20, blank=True, default="18K")
    budget = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    notes = models.TextField(blank=True, default="")
    status = models.CharField(max_length=30, default="NEW", db_index=True)
    reference_files = models.JSONField(default=list, blank=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Custom #{self.pk} ({self.customer_name or self.status})"
