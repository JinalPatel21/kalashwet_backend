from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView
from crm.models import (
    CustomerProfile,
    CustomerRateBooking,
    NotificationLog,
    NotificationTemplate,
    SalesStaff,
    SavingSchemePlan,
    SchemeEnrollment,
    StaffAttendance,
    StaffPayrollRun,
)
from crm.serializers import (
    CustomerProfileSerializer,
    CustomerRateBookingSerializer,
    LoyaltyTransactionSerializer,
    NotificationLogSerializer,
    NotificationTemplateSerializer,
    SalesStaffSerializer,
    SavingSchemePlanSerializer,
    SchemeEnrollmentSerializer,
    StaffAttendanceSerializer,
    StaffPayrollRunSerializer,
)
from crm.services import (
    adjust_customer_loyalty,
    compute_staff_commissions,
    create_rate_booking,
    create_scheme_enrollment,
    dispatch_notification,
    ensure_default_crm_masters,
    generate_monthly_payroll,
    get_crm_overview,
    pay_payroll_run,
    record_scheme_installment,
    redeem_scheme_enrollment,
    settle_rate_booking,
)


class CrmOverviewView(ERPAPIView):
    erp_module = "CRM"
    erp_permission_key = "CRM"

    def get(self, request):
        return self.respond(get_crm_overview())


class CustomerCollectionView(ERPListCreateAPIView):
    erp_module = "CRM"
    erp_permission_key = "CRM"
    serializer_class = CustomerProfileSerializer

    def get_queryset(self):
        return CustomerProfile.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        return self.respond(self.get_serializer(obj).data, "Customer profile saved.", 201)


class CustomerDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "CRM"
    erp_permission_key = "CRM"
    serializer_class = CustomerProfileSerializer

    def get_queryset(self):
        return CustomerProfile.objects.active()

    def get_object(self):
        pk = str(self.kwargs.get("pk") or "")
        obj = self.get_queryset().filter(pk=int(pk)).first() if pk.isdigit() else None
        if not obj:
            raise NotFound("Customer profile not found.")
        return obj

    def retrieve(self, request, *args, **kwargs):
        obj = self.get_object()
        data = self.get_serializer(obj).data
        data["loyaltyHistory"] = LoyaltyTransactionSerializer(obj.loyalty_transactions.filter(is_active=True)[:50], many=True).data
        return self.respond(data)

    def update(self, request, *args, **kwargs):
        obj = self.get_object()
        serializer = self.get_serializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Customer profile updated.")

    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        obj.is_active = False
        obj.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Customer profile deleted.")


class CustomerLoyaltyView(ERPAPIView):
    erp_module = "CRM"
    erp_permission_key = "CRM"

    def post(self, request, pk):
        try:
            updated = adjust_customer_loyalty(pk, request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        if not updated:
            return self.error("Customer profile not found.", status=404)
        return self.respond(updated, "Customer loyalty/wallet updated.")


class SchemePlanCollectionView(ERPListCreateAPIView):
    erp_module = "SCHEMES"
    erp_permission_key = "SCHEMES"
    serializer_class = SavingSchemePlanSerializer

    def get_queryset(self):
        ensure_default_crm_masters()
        return SavingSchemePlan.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Scheme plan created.", 201)


class SchemeEnrollmentCollectionView(ERPListCreateAPIView):
    erp_module = "SCHEMES"
    erp_permission_key = "SCHEMES"
    serializer_class = SchemeEnrollmentSerializer

    def get_queryset(self):
        return SchemeEnrollment.objects.active().select_related("plan", "customer").prefetch_related("installments")

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        try:
            created = create_scheme_enrollment(request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        return self.respond(created, "Customer enrolled in Gold Saving Scheme.", 201)


class SchemeActionView(ERPAPIView):
    erp_module = "SCHEMES"
    erp_permission_key = "SCHEMES"
    action = "installment"

    def post(self, request, pk):
        try:
            result = record_scheme_installment(pk, request.data) if self.action == "installment" else redeem_scheme_enrollment(pk, request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        if not result:
            return self.error("Scheme enrollment not found.", status=404)
        msg = "Scheme installment recorded." if self.action == "installment" else "Scheme marked redeemed."
        return self.respond(result, msg)


class StaffCollectionView(ERPListCreateAPIView):
    erp_module = "STAFF_HR"
    erp_permission_key = "STAFF_HR"
    serializer_class = SalesStaffSerializer

    def get_queryset(self):
        return SalesStaff.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Sales staff member added.", 201)


class StaffAttendanceView(ERPAPIView):
    erp_module = "STAFF_HR"
    erp_permission_key = "STAFF_HR"

    def get(self, request):
        rows = StaffAttendanceSerializer(StaffAttendance.objects.active().select_related("staff")[:200], many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def post(self, request):
        data = dict(request.data or {})
        staff_id = data.get("staffId") or data.get("staff_id")
        staff = SalesStaff.objects.active().filter(pk=int(staff_id)).first() if str(staff_id).isdigit() else None
        if not staff:
            return self.error("Valid staff member is required.", status=400)
        att_date = data.get("attendanceDate") or data.get("date")
        if not att_date:
            return self.error("Attendance date is required.", status=400)
        row, _ = StaffAttendance.objects.update_or_create(
            staff=staff,
            attendance_date=att_date,
            defaults={
                "status": str(data.get("status") or "PRESENT").upper(),
                "check_in": data.get("checkIn") or "",
                "check_out": data.get("checkOut") or "",
                "notes": data.get("notes") or "",
                "is_active": True,
            },
        )
        return self.respond(StaffAttendanceSerializer(row).data, "Attendance marked.", status=201)


class StaffCommissionSummaryView(ERPAPIView):
    erp_module = "STAFF_HR"
    erp_permission_key = "STAFF_HR"

    def get(self, request):
        month = request.query_params.get("month")
        return self.respond(compute_staff_commissions(month))


class NotificationTemplateView(ERPListCreateAPIView):
    erp_module = "NOTIFICATIONS"
    erp_permission_key = "NOTIFICATIONS"
    serializer_class = NotificationTemplateSerializer

    def get_queryset(self):
        ensure_default_crm_masters()
        return NotificationTemplate.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Notification template saved.", 201)


class NotificationLogView(ERPAPIView):
    erp_module = "NOTIFICATIONS"
    erp_permission_key = "NOTIFICATIONS"

    def get(self, request):
        ensure_default_crm_masters()
        rows = NotificationLogSerializer(NotificationLog.objects.active()[:200], many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})


class NotificationSendView(ERPAPIView):
    erp_module = "NOTIFICATIONS"
    erp_permission_key = "NOTIFICATIONS"

    def post(self, request):
        try:
            logged = dispatch_notification(request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        return self.respond(logged, "Notification logged & ready to send.", status=201)


class RateBookingCollectionView(ERPListCreateAPIView):
    erp_module = "SCHEMES"
    erp_permission_key = "SCHEMES"
    serializer_class = CustomerRateBookingSerializer

    def get_queryset(self):
        return CustomerRateBooking.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        try:
            created = create_rate_booking(request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        return self.respond(created, "Bhav Bandhan rate booking recorded.", 201)


class RateBookingSettleView(ERPAPIView):
    erp_module = "SCHEMES"
    erp_permission_key = "SCHEMES"

    def post(self, request, pk):
        try:
            updated = settle_rate_booking(pk, request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        if not updated:
            return self.error("Rate booking not found.", status=404)
        return self.respond(updated, "Rate booking settled.")


class StaffPayrollView(ERPAPIView):
    erp_module = "STAFF_HR"
    erp_permission_key = "STAFF_HR"

    def get(self, request):
        month = (request.query_params.get("month") or "").strip()
        qs = StaffPayrollRun.objects.active().select_related("staff")
        if month:
            qs = qs.filter(payroll_month=month)
        return self.respond(StaffPayrollRunSerializer(qs, many=True).data)

    def post(self, request):
        body = request.data or {}
        month = body.get("month")
        working_days = body.get("workingDays", 26)
        pf_pct = body.get("pfPct", 0)
        esic_pct = body.get("esicPct", 0)
        professional_tax = body.get("professionalTax", 0)
        return self.respond(
            generate_monthly_payroll(month, working_days, pf_pct=pf_pct, esic_pct=esic_pct, professional_tax=professional_tax),
            "Monthly payroll calculated.",
            status=201,
        )


class StaffPayrollPayView(ERPAPIView):
    erp_module = "STAFF_HR"
    erp_permission_key = "STAFF_HR"

    def post(self, request, pk):
        try:
            paid = pay_payroll_run(pk, request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        if not paid:
            return self.error("Payroll run not found.", status=404)
        return self.respond(paid, "Salary paid and posted to Operating Expenses.")


def _phone_digits(value):
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits[-10:]


class PublicSchemePassbookView(ERPAPIView):
    """Public passbook lookup. Both the enrollment number and the customer's
    full registered mobile number must match; a mismatch and an unknown
    enrollment return the same 404 so neither can be probed separately."""
    permission_classes = [AllowAny]
    throttle_scope = "public_lookup"

    def get(self, request):
        enrollment_no = (request.query_params.get("enrollmentNumber") or "").strip()
        phone = _phone_digits(request.query_params.get("phone"))
        if not enrollment_no or len(phone) != 10:
            return self.error("Enter the enrollment number and the registered 10-digit mobile number.", status=400)
        qs = SchemeEnrollment.objects.active().select_related("plan").prefetch_related("installments").filter(enrollment_number__iexact=enrollment_no)
        obj = qs.first()
        if not obj or _phone_digits(obj.customer_phone) != phone:
            return self.error("No passbook matches this enrollment number and mobile number.", status=404)
        return self.respond(SchemeEnrollmentSerializer(obj).data)
