from django.db import models
from core.base import ActiveModel, MoneyField, WeightField


class CustomerProfile(ActiveModel):
    name = models.CharField(max_length=180, db_index=True)
    phone = models.CharField(max_length=30, db_index=True, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    customer_type = models.CharField(max_length=30, default="B2C", db_index=True)  # B2C | B2B_DEALER
    pan_number = models.CharField(max_length=20, blank=True, default="")
    aadhaar_last4 = models.CharField(max_length=8, blank=True, default="")
    gstin = models.CharField(max_length=30, blank=True, default="")
    kyc_verified = models.BooleanField(default=False)
    address = models.TextField(blank=True, default="")
    city = models.CharField(max_length=100, blank=True, default="")
    state = models.CharField(max_length=80, blank=True, default="")
    date_of_birth = models.CharField(max_length=20, blank=True, default="")
    anniversary_date = models.CharField(max_length=20, blank=True, default="")
    ring_size = models.CharField(max_length=30, blank=True, default="")
    bangle_size = models.CharField(max_length=30, blank=True, default="")
    loyalty_points = models.IntegerField(default=0)
    wallet_balance = MoneyField()
    b2b_tier = models.CharField(max_length=40, blank=True, default="STANDARD")
    b2b_discount_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    notes = models.TextField(blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-updated_at", "-id"]

    def __str__(self):
        return f"{self.name} ({self.phone or self.customer_type})"


class LoyaltyTransaction(ActiveModel):
    customer = models.ForeignKey(CustomerProfile, on_delete=models.CASCADE, related_name="loyalty_transactions")
    tx_type = models.CharField(max_length=30, db_index=True)  # EARN | REDEEM | WALLET_CREDIT | WALLET_DEBIT
    points_delta = models.IntegerField(default=0)
    amount_delta = MoneyField()
    tx_date = models.CharField(max_length=20, blank=True, default="")
    reference = models.CharField(max_length=120, blank=True, default="")
    notes = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-id"]


class SavingSchemePlan(ActiveModel):
    code = models.CharField(max_length=40, unique=True, db_index=True)
    name = models.CharField(max_length=180)
    scheme_type = models.CharField(max_length=30, default="FIXED_AMOUNT")  # FIXED_AMOUNT | FLEXI_GOLD
    duration_months = models.PositiveIntegerField(default=11)
    bonus_months = models.DecimalField(max_digits=4, decimal_places=2, default=1)
    min_monthly_amount = MoneyField(default=2000)
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class SchemeEnrollment(ActiveModel):
    enrollment_number = models.CharField(max_length=80, unique=True, db_index=True)
    plan = models.ForeignKey(SavingSchemePlan, on_delete=models.PROTECT, related_name="enrollments")
    customer = models.ForeignKey(CustomerProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name="scheme_enrollments")
    customer_name = models.CharField(max_length=180)
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    monthly_amount = MoneyField()
    start_date = models.CharField(max_length=20, db_index=True)
    maturity_date = models.CharField(max_length=20, blank=True, default="")
    paid_months = models.PositiveIntegerField(default=0)
    total_paid_amount = MoneyField()
    accumulated_gold_grams = WeightField()
    bonus_amount = MoneyField()
    status = models.CharField(max_length=30, default="ACTIVE", db_index=True)  # ACTIVE | MATURED | REDEEMED | CANCELLED
    redeemed_invoice_id = models.CharField(max_length=80, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"{self.enrollment_number} ({self.customer_name})"


class SchemeInstallment(ActiveModel):
    enrollment = models.ForeignKey(SchemeEnrollment, on_delete=models.CASCADE, related_name="installments")
    installment_number = models.PositiveIntegerField(default=1)
    paid_date = models.CharField(max_length=20, db_index=True)
    amount = MoneyField()
    gold_rate_per_gram = MoneyField()
    gold_grams = WeightField()
    payment_mode = models.CharField(max_length=60, default="Cash")
    receipt_number = models.CharField(max_length=80, db_index=True)
    notes = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["installment_number", "id"]


class SalesStaff(ActiveModel):
    name = models.CharField(max_length=160, db_index=True)
    phone = models.CharField(max_length=30, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    designation = models.CharField(max_length=80, blank=True, default="Sales Executive")
    monthly_target = MoneyField()
    base_salary = MoneyField()
    commission_gold_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0.5)
    commission_diamond_pct = models.DecimalField(max_digits=5, decimal_places=2, default=1.5)
    commission_solitaire_pct = models.DecimalField(max_digits=5, decimal_places=2, default=1.0)
    status = models.CharField(max_length=20, default="ACTIVE", db_index=True)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return self.name


class StaffAttendance(ActiveModel):
    staff = models.ForeignKey(SalesStaff, on_delete=models.CASCADE, related_name="attendance_logs")
    attendance_date = models.CharField(max_length=20, db_index=True)
    status = models.CharField(max_length=20, default="PRESENT")  # PRESENT | HALF_DAY | ABSENT | LEAVE
    check_in = models.CharField(max_length=20, blank=True, default="")
    check_out = models.CharField(max_length=20, blank=True, default="")
    notes = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-attendance_date", "-id"]


class NotificationTemplate(ActiveModel):
    code = models.CharField(max_length=60, unique=True, db_index=True)
    title = models.CharField(max_length=180)
    channel = models.CharField(max_length=20, default="WHATSAPP")  # WHATSAPP | SMS | EMAIL
    trigger_event = models.CharField(max_length=60, default="CUSTOM")
    subject = models.CharField(max_length=180, blank=True, default="")
    body_template = models.TextField()
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["title", "id"]


class NotificationLog(ActiveModel):
    channel = models.CharField(max_length=20, default="WHATSAPP", db_index=True)
    recipient_name = models.CharField(max_length=160, blank=True, default="")
    recipient_contact = models.CharField(max_length=120, blank=True, default="")
    trigger_event = models.CharField(max_length=60, default="CUSTOM")
    subject = models.CharField(max_length=180, blank=True, default="")
    message_body = models.TextField()
    status = models.CharField(max_length=20, default="LOGGED", db_index=True)
    share_url = models.TextField(blank=True, default="")
    reference = models.CharField(max_length=120, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]


class CustomerRateBooking(ActiveModel):
    booking_number = models.CharField(max_length=80, unique=True, db_index=True)
    booking_date = models.CharField(max_length=20, db_index=True)
    customer = models.ForeignKey(CustomerProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name="rate_bookings")
    customer_name = models.CharField(max_length=180)
    customer_phone = models.CharField(max_length=30, blank=True, default="")
    purity = models.CharField(max_length=20, default="22K")
    locked_rate_per_gram = MoneyField()
    advance_amount = MoneyField()
    booked_gold_grams = WeightField()
    expiry_date = models.CharField(max_length=20, blank=True, default="")
    payment_mode = models.CharField(max_length=60, default="Bank Transfer")
    status = models.CharField(max_length=30, default="ACTIVE", db_index=True)  # ACTIVE | SETTLED | CANCELLED
    settled_invoice_id = models.CharField(max_length=80, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-id"]


class StaffPayrollRun(ActiveModel):
    staff = models.ForeignKey(SalesStaff, on_delete=models.CASCADE, related_name="payroll_runs")
    payroll_month = models.CharField(max_length=10, db_index=True)  # YYYY-MM
    working_days = models.PositiveIntegerField(default=26)
    present_days = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    base_salary_earned = MoneyField()
    commission_earned = MoneyField()
    upad_deduction = MoneyField()
    bonus_amount = MoneyField()
    net_payable = MoneyField()
    payment_mode = models.CharField(max_length=60, default="Bank Transfer")
    status = models.CharField(max_length=20, default="GENERATED", db_index=True)  # GENERATED | PAID
    paid_date = models.CharField(max_length=20, blank=True, default="")
    expense_id = models.CharField(max_length=80, blank=True, default="")
    notes = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-payroll_month", "-id"]
