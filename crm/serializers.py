from rest_framework import serializers

from crm.models import (
    CustomerProfile,
    CustomerRateBooking,
    LoyaltyTransaction,
    NotificationLog,
    NotificationTemplate,
    SalesStaff,
    SavingSchemePlan,
    SchemeEnrollment,
    SchemeInstallment,
    StaffAttendance,
    StaffPayrollRun,
)


class _IdMixin(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()

    def get_id(self, obj):
        return str(obj.pk)


class LoyaltyTransactionSerializer(_IdMixin):
    customerId = serializers.SerializerMethodField()
    txType = serializers.CharField(source="tx_type")
    pointsDelta = serializers.IntegerField(source="points_delta")
    amountDelta = serializers.FloatField(source="amount_delta")
    txDate = serializers.CharField(source="tx_date", required=False, allow_blank=True, default="")

    class Meta:
        model = LoyaltyTransaction
        fields = ["id", "customerId", "txType", "pointsDelta", "amountDelta", "txDate", "reference", "notes", "created_at"]

    def get_customerId(self, obj):
        return str(obj.customer_id)


class CustomerProfileSerializer(_IdMixin):
    customerType = serializers.CharField(source="customer_type", required=False, default="B2C")
    panNumber = serializers.CharField(source="pan_number", required=False, allow_blank=True, default="")
    aadhaarLast4 = serializers.CharField(source="aadhaar_last4", required=False, allow_blank=True, default="")
    kycVerified = serializers.BooleanField(source="kyc_verified", required=False, default=False)
    dateOfBirth = serializers.CharField(source="date_of_birth", required=False, allow_blank=True, default="")
    anniversaryDate = serializers.CharField(source="anniversary_date", required=False, allow_blank=True, default="")
    ringSize = serializers.CharField(source="ring_size", required=False, allow_blank=True, default="")
    bangleSize = serializers.CharField(source="bangle_size", required=False, allow_blank=True, default="")
    loyaltyPoints = serializers.IntegerField(source="loyalty_points", required=False, default=0)
    walletBalance = serializers.FloatField(source="wallet_balance", required=False, default=0)
    b2bTier = serializers.CharField(source="b2b_tier", required=False, allow_blank=True, default="STANDARD")
    b2bDiscountPct = serializers.FloatField(source="b2b_discount_pct", required=False, default=0)

    class Meta:
        model = CustomerProfile
        fields = [
            "id", "name", "phone", "email", "customerType", "panNumber", "aadhaarLast4",
            "gstin", "kycVerified", "address", "city", "state", "dateOfBirth", "anniversaryDate",
            "ringSize", "bangleSize", "loyaltyPoints", "walletBalance", "b2bTier", "b2bDiscountPct",
            "notes", "extra", "created_at", "updated_at",
        ]


class SavingSchemePlanSerializer(_IdMixin):
    schemeType = serializers.CharField(source="scheme_type", required=False, default="FIXED_AMOUNT")
    durationMonths = serializers.IntegerField(source="duration_months", required=False, default=11)
    bonusMonths = serializers.FloatField(source="bonus_months", required=False, default=1)
    minMonthlyAmount = serializers.FloatField(source="min_monthly_amount", required=False, default=2000)

    class Meta:
        model = SavingSchemePlan
        fields = ["id", "code", "name", "schemeType", "durationMonths", "bonusMonths", "minMonthlyAmount", "notes", "created_at"]


class SchemeInstallmentSerializer(_IdMixin):
    enrollmentId = serializers.SerializerMethodField()
    installmentNumber = serializers.IntegerField(source="installment_number")
    paidDate = serializers.CharField(source="paid_date")
    amount = serializers.FloatField()
    goldRatePerGram = serializers.FloatField(source="gold_rate_per_gram")
    goldGrams = serializers.FloatField(source="gold_grams")
    paymentMode = serializers.CharField(source="payment_mode")
    receiptNumber = serializers.CharField(source="receipt_number")

    class Meta:
        model = SchemeInstallment
        fields = [
            "id", "enrollmentId", "installmentNumber", "paidDate", "amount",
            "goldRatePerGram", "goldGrams", "paymentMode", "receiptNumber", "notes",
        ]

    def get_enrollmentId(self, obj):
        return str(obj.enrollment_id)


class SchemeEnrollmentSerializer(_IdMixin):
    enrollmentNumber = serializers.CharField(source="enrollment_number", required=False)
    planId = serializers.SerializerMethodField()
    planName = serializers.SerializerMethodField()
    schemeType = serializers.SerializerMethodField()
    durationMonths = serializers.SerializerMethodField()
    bonusMonths = serializers.SerializerMethodField()
    customerId = serializers.SerializerMethodField()
    customerName = serializers.CharField(source="customer_name")
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True, default="")
    monthlyAmount = serializers.FloatField(source="monthly_amount")
    startDate = serializers.CharField(source="start_date")
    maturityDate = serializers.CharField(source="maturity_date", required=False, allow_blank=True, default="")
    paidMonths = serializers.IntegerField(source="paid_months", required=False, default=0)
    totalPaidAmount = serializers.FloatField(source="total_paid_amount", required=False, default=0)
    accumulatedGoldGrams = serializers.FloatField(source="accumulated_gold_grams", required=False, default=0)
    bonusAmount = serializers.FloatField(source="bonus_amount", required=False, default=0)
    redeemedInvoiceId = serializers.CharField(source="redeemed_invoice_id", required=False, allow_blank=True, default="")
    installments = SchemeInstallmentSerializer(many=True, read_only=True)

    class Meta:
        model = SchemeEnrollment
        fields = [
            "id", "enrollmentNumber", "planId", "planName", "schemeType", "durationMonths", "bonusMonths",
            "customerId", "customerName", "customerPhone", "monthlyAmount", "startDate", "maturityDate",
            "paidMonths", "totalPaidAmount", "accumulatedGoldGrams", "bonusAmount", "status",
            "redeemedInvoiceId", "notes", "installments", "created_at",
        ]

    def get_planId(self, obj):
        return str(obj.plan_id)

    def get_planName(self, obj):
        return obj.plan.name if obj.plan_id else ""

    def get_schemeType(self, obj):
        return obj.plan.scheme_type if obj.plan_id else "FIXED_AMOUNT"

    def get_durationMonths(self, obj):
        return obj.plan.duration_months if obj.plan_id else 11

    def get_bonusMonths(self, obj):
        return float(obj.plan.bonus_months) if obj.plan_id else 1.0

    def get_customerId(self, obj):
        return str(obj.customer_id) if obj.customer_id else ""


class SalesStaffSerializer(_IdMixin):
    monthlyTarget = serializers.FloatField(source="monthly_target", required=False, default=0)
    baseSalary = serializers.FloatField(source="base_salary", required=False, default=0)
    commissionGoldPct = serializers.FloatField(source="commission_gold_pct", required=False, default=0.5)
    commissionDiamondPct = serializers.FloatField(source="commission_diamond_pct", required=False, default=1.5)
    commissionSolitairePct = serializers.FloatField(source="commission_solitaire_pct", required=False, default=1.0)

    class Meta:
        model = SalesStaff
        fields = [
            "id", "name", "phone", "email", "designation", "monthlyTarget", "baseSalary",
            "commissionGoldPct", "commissionDiamondPct", "commissionSolitairePct", "status", "extra", "created_at",
        ]


class StaffAttendanceSerializer(_IdMixin):
    staffId = serializers.SerializerMethodField()
    staffName = serializers.SerializerMethodField()
    attendanceDate = serializers.CharField(source="attendance_date")
    checkIn = serializers.CharField(source="check_in", required=False, allow_blank=True, default="")
    checkOut = serializers.CharField(source="check_out", required=False, allow_blank=True, default="")

    class Meta:
        model = StaffAttendance
        fields = ["id", "staffId", "staffName", "attendanceDate", "status", "checkIn", "checkOut", "notes"]

    def get_staffId(self, obj):
        return str(obj.staff_id)

    def get_staffName(self, obj):
        return obj.staff.name if obj.staff_id else ""


class NotificationTemplateSerializer(_IdMixin):
    triggerEvent = serializers.CharField(source="trigger_event", required=False, default="CUSTOM")
    bodyTemplate = serializers.CharField(source="body_template")

    class Meta:
        model = NotificationTemplate
        fields = ["id", "code", "title", "channel", "triggerEvent", "subject", "bodyTemplate", "extra"]


class NotificationLogSerializer(_IdMixin):
    recipientName = serializers.CharField(source="recipient_name")
    recipientContact = serializers.CharField(source="recipient_contact")
    triggerEvent = serializers.CharField(source="trigger_event")
    messageBody = serializers.CharField(source="message_body")
    shareUrl = serializers.CharField(source="share_url")

    class Meta:
        model = NotificationLog
        fields = [
            "id", "channel", "recipientName", "recipientContact", "triggerEvent",
            "subject", "messageBody", "status", "shareUrl", "reference", "created_at",
        ]


class CustomerRateBookingSerializer(_IdMixin):
    bookingNumber = serializers.CharField(source="booking_number", required=False)
    bookingDate = serializers.CharField(source="booking_date", required=False)
    customerId = serializers.SerializerMethodField()
    customerName = serializers.CharField(source="customer_name")
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True, default="")
    lockedRatePerGram = serializers.FloatField(source="locked_rate_per_gram")
    advanceAmount = serializers.FloatField(source="advance_amount")
    bookedGoldGrams = serializers.FloatField(source="booked_gold_grams", required=False, default=0)
    expiryDate = serializers.CharField(source="expiry_date", required=False, allow_blank=True, default="")
    paymentMode = serializers.CharField(source="payment_mode", required=False, default="Bank Transfer")
    settledInvoiceId = serializers.CharField(source="settled_invoice_id", required=False, allow_blank=True, default="")

    class Meta:
        model = CustomerRateBooking
        fields = [
            "id", "bookingNumber", "bookingDate", "customerId", "customerName", "customerPhone",
            "purity", "lockedRatePerGram", "advanceAmount", "bookedGoldGrams",
            "expiryDate", "paymentMode", "status", "settledInvoiceId", "notes", "created_at",
        ]

    def get_customerId(self, obj):
        return str(obj.customer_id) if obj.customer_id else ""


class StaffPayrollRunSerializer(_IdMixin):
    staffId = serializers.SerializerMethodField()
    staffName = serializers.SerializerMethodField()
    designation = serializers.SerializerMethodField()
    payrollMonth = serializers.CharField(source="payroll_month")
    workingDays = serializers.IntegerField(source="working_days")
    presentDays = serializers.FloatField(source="present_days")
    baseSalaryEarned = serializers.FloatField(source="base_salary_earned")
    commissionEarned = serializers.FloatField(source="commission_earned")
    upadDeduction = serializers.FloatField(source="upad_deduction")
    bonusAmount = serializers.FloatField(source="bonus_amount")
    netPayable = serializers.FloatField(source="net_payable")
    paymentMode = serializers.CharField(source="payment_mode")
    paidDate = serializers.CharField(source="paid_date", required=False, allow_blank=True, default="")
    expenseId = serializers.CharField(source="expense_id", required=False, allow_blank=True, default="")

    class Meta:
        model = StaffPayrollRun
        fields = [
            "id", "staffId", "staffName", "designation", "payrollMonth", "workingDays", "presentDays",
            "baseSalaryEarned", "commissionEarned", "upadDeduction", "bonusAmount", "netPayable",
            "paymentMode", "status", "paidDate", "expenseId", "notes", "created_at",
        ]

    def get_staffId(self, obj):
        return str(obj.staff_id)

    def get_staffName(self, obj):
        return obj.staff.name if obj.staff_id else ""

    def get_designation(self, obj):
        return obj.staff.designation if obj.staff_id else ""
