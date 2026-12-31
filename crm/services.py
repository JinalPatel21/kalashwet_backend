from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote
from django.db import transaction

from billing.models import TaxInvoice
from core.base import make_code, now_iso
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
from crm.serializers import (
    CustomerProfileSerializer,
    CustomerRateBookingSerializer,
    NotificationLogSerializer,
    NotificationTemplateSerializer,
    SalesStaffSerializer,
    SavingSchemePlanSerializer,
    SchemeEnrollmentSerializer,
    StaffAttendanceSerializer,
    StaffPayrollRunSerializer,
)

DEFAULT_SCHEME_PLANS = [
    {
        "code": "SWARNA-11-1",
        "name": "Kalashwet Swarna 11+1 Monthly Plan",
        "scheme_type": "FIXED_AMOUNT",
        "duration_months": 11,
        "bonus_months": Decimal("1.00"),
        "min_monthly_amount": Decimal("5000.00"),
        "notes": "Pay 11 fixed monthly installments and receive 1 full month bonus on maturity.",
    },
    {
        "code": "FLEXI-22K-GOLD",
        "name": "Flexi 22K Weight Accumulation Plan",
        "scheme_type": "FLEXI_GOLD",
        "duration_months": 11,
        "bonus_months": Decimal("0.50"),
        "min_monthly_amount": Decimal("2500.00"),
        "notes": "Locks 22K gold weight at each installment day live rate; half-month bonus on maturity.",
    },
]

DEFAULT_NOTIFICATION_TEMPLATES = [
    {
        "code": "QUOTATION_SHARE",
        "title": "Quotation Ready on WhatsApp",
        "channel": "WHATSAPP",
        "trigger_event": "QUOTATION_SENT",
        "subject": "Jewellery Estimate {{reference}}",
        "body_template": "Namaste {{customerName}}, thank you for visiting us. Your estimate {{reference}} for Rs.{{amount}} is ready.",
    },
    {
        "code": "ORDER_READY",
        "title": "Custom Jewellery Order Ready for Delivery",
        "channel": "WHATSAPP",
        "trigger_event": "ORDER_READY",
        "subject": "Order Ready {{reference}}",
        "body_template": "Namaste {{customerName}}, your bespoke piece for order {{reference}} has cleared QC & BIS HUID and is ready for showroom collection.",
    },
    {
        "code": "SCHEME_REMINDER",
        "title": "Monthly Gold Scheme Installment Reminder",
        "channel": "WHATSAPP",
        "trigger_event": "SCHEME_REMINDER",
        "subject": "Scheme Installment Due {{reference}}",
        "body_template": "Namaste {{customerName}}, your monthly installment of Rs.{{amount}} for scheme {{reference}} is due.",
    },
    {
        "code": "REPAIR_DUE",
        "title": "Repair / Service Ready Notification",
        "channel": "WHATSAPP",
        "trigger_event": "REPAIR_DUE",
        "subject": "Repair Ready {{reference}}",
        "body_template": "Namaste {{customerName}}, your jewellery service ticket {{reference}} is complete and ready for pickup.",
    },
    {
        "code": "OCCASION_WISH",
        "title": "Birthday / Anniversary Privilege Greeting",
        "channel": "WHATSAPP",
        "trigger_event": "OCCASION_WISH",
        "subject": "Special Wishes from our Showroom",
        "body_template": "Warm wishes to you {{customerName}} on your special occasion! Enjoy your loyalty privilege on your next visit.",
    },
]


def _dec(val, default="0"):
    try:
        return Decimal(str(val)) if val not in (None, "") else Decimal(default)
    except Exception:
        return Decimal(default)


def _today_str():
    return now_iso()[:10]


def ensure_default_crm_masters():
    if not SavingSchemePlan.objects.active().exists():
        for plan in DEFAULT_SCHEME_PLANS:
            SavingSchemePlan.objects.get_or_create(code=plan["code"], defaults=plan)
    if not NotificationTemplate.objects.active().exists():
        for tpl in DEFAULT_NOTIFICATION_TEMPLATES:
            NotificationTemplate.objects.get_or_create(code=tpl["code"], defaults=tpl)


def _days_until_anniversary_or_dob(mmdd_str, today):
    if not mmdd_str or len(mmdd_str) < 10:
        return None
    try:
        month, day = int(mmdd_str[5:7]), int(mmdd_str[8:10])
        candidate = date(today.year, month, day)
        if candidate < today:
            candidate = date(today.year + 1, month, day)
        return (candidate - today).days
    except ValueError:
        return None


def get_crm_overview():
    ensure_default_crm_masters()
    customers = list(CustomerProfile.objects.active())
    invoices = list(TaxInvoice.objects.active())
    today = date.today()

    spend_by_phone = {}
    spend_by_name = {}
    for inv in invoices:
        total = float(inv.total_amount or 0) - float((inv.metadata or {}).get("creditNoteTotal") or 0)
        phone = (inv.customer_phone or "").strip()
        name = (inv.customer_name or "").strip().lower()
        if phone:
            bucket = spend_by_phone.setdefault(phone, {"spend": 0.0, "count": 0})
            bucket["spend"] += total
            bucket["count"] += 1
        if name:
            bucket = spend_by_name.setdefault(name, {"spend": 0.0, "count": 0})
            bucket["spend"] += total
            bucket["count"] += 1

    serialized = CustomerProfileSerializer(customers, many=True).data
    upcoming_occasions = []
    for row in serialized:
        phone = (row.get("phone") or "").strip()
        name_key = (row.get("name") or "").strip().lower()
        stats = spend_by_phone.get(phone) or spend_by_name.get(name_key) or {"spend": 0.0, "count": 0}
        row["lifetimeSpend"] = round(stats["spend"], 2)
        row["invoiceCount"] = stats["count"]
        row["pmlaKycRequired"] = stats["spend"] >= 200000 and not row.get("panNumber")

        for field, label in (("dateOfBirth", "Birthday"), ("anniversaryDate", "Anniversary")):
            days = _days_until_anniversary_or_dob(row.get(field), today)
            if days is not None and days <= 30:
                upcoming_occasions.append({
                    "customerId": row["id"],
                    "customerName": row["name"],
                    "phone": row.get("phone") or "",
                    "occasion": label,
                    "date": row[field],
                    "inDays": days,
                })

    upcoming_occasions.sort(key=lambda item: item["inDays"])
    return {
        "customers": serialized,
        "upcomingOccasions": upcoming_occasions,
        "summary": {
            "totalCustomers": len(serialized),
            "b2bDealers": sum(1 for c in serialized if c.get("customerType") == "B2B_DEALER"),
            "kycVerified": sum(1 for c in serialized if c.get("kycVerified")),
            "totalWalletLiability": round(sum(float(c.get("walletBalance") or 0) for c in serialized), 2),
        },
    }


@transaction.atomic
def adjust_customer_loyalty(customer_pk, payload):
    customer = CustomerProfile.objects.active().select_for_update().filter(pk=int(customer_pk)).first() if str(customer_pk).isdigit() else None
    if not customer:
        return None
    data = dict(payload or {})
    tx_type = str(data.get("txType") or data.get("tx_type") or "EARN").upper()
    points = int(data.get("points") or data.get("pointsDelta") or 0)
    amount = _dec(data.get("amount") or data.get("amountDelta") or 0)

    if tx_type == "EARN":
        customer.loyalty_points += abs(points)
        points_delta, amount_delta = abs(points), Decimal("0.00")
    elif tx_type == "REDEEM":
        if points <= 0 or customer.loyalty_points < points:
            raise ValueError("Insufficient loyalty points balance.")
        customer.loyalty_points -= points
        points_delta, amount_delta = -points, Decimal("0.00")
    elif tx_type == "WALLET_CREDIT":
        if amount <= 0:
            raise ValueError("Wallet credit amount must be positive.")
        customer.wallet_balance += amount
        points_delta, amount_delta = 0, amount
    elif tx_type == "WALLET_DEBIT":
        if amount <= 0 or customer.wallet_balance < amount:
            raise ValueError("Insufficient store credit wallet balance.")
        customer.wallet_balance -= amount
        points_delta, amount_delta = 0, -amount
    else:
        raise ValueError("Invalid loyalty transaction type.")

    customer.save(update_fields=["loyalty_points", "wallet_balance", "updated_at"])
    LoyaltyTransaction.objects.create(
        customer=customer,
        tx_type=tx_type,
        points_delta=points_delta,
        amount_delta=amount_delta,
        tx_date=data.get("txDate") or _today_str(),
        reference=data.get("reference") or "",
        notes=data.get("notes") or "",
    )
    return CustomerProfileSerializer(customer).data


@transaction.atomic
def create_scheme_enrollment(payload):
    ensure_default_crm_masters()
    data = dict(payload or {})
    plan_id = data.get("planId") or data.get("plan_id")
    plan = SavingSchemePlan.objects.active().filter(pk=int(plan_id)).first() if str(plan_id).isdigit() else SavingSchemePlan.objects.active().first()
    if not plan:
        raise ValueError("Select a valid Gold Saving Scheme plan.")

    customer_id = data.get("customerId") or data.get("customer_id")
    customer = CustomerProfile.objects.active().filter(pk=int(customer_id)).first() if str(customer_id).isdigit() else None
    customer_name = (data.get("customerName") or (customer.name if customer else "")).strip()
    if not customer_name:
        raise ValueError("Customer name is required.")

    monthly_amount = _dec(data.get("monthlyAmount") or plan.min_monthly_amount)
    if monthly_amount <= 0:
        raise ValueError("Monthly installment amount must be positive.")

    start_str = data.get("startDate") or _today_str()
    try:
        start_dt = date.fromisoformat(start_str[:10])
    except ValueError:
        start_dt = date.today()
    maturity_str = data.get("maturityDate") or (start_dt + timedelta(days=30 * int(plan.duration_months))).isoformat()

    enrollment = SchemeEnrollment.objects.create(
        enrollment_number=data.get("enrollmentNumber") or make_code("SCH"),
        plan=plan,
        customer=customer,
        customer_name=customer_name,
        customer_phone=data.get("customerPhone") or (customer.phone if customer else ""),
        monthly_amount=monthly_amount,
        start_date=start_str,
        maturity_date=maturity_str,
        notes=data.get("notes") or "",
    )
    return SchemeEnrollmentSerializer(enrollment).data


@transaction.atomic
def record_scheme_installment(enrollment_pk, payload):
    enrollment = SchemeEnrollment.objects.active().select_for_update().filter(pk=int(enrollment_pk)).first() if str(enrollment_pk).isdigit() else None
    if not enrollment:
        return None
    if enrollment.status in {"REDEEMED", "CANCELLED"}:
        raise ValueError(f"Cannot record installment on a {enrollment.status.lower()} enrollment.")

    data = dict(payload or {})
    amount = _dec(data.get("amount") or enrollment.monthly_amount)
    if amount <= 0:
        raise ValueError("Installment amount must be greater than zero.")
    gold_rate = _dec(data.get("goldRatePerGram") or data.get("goldRate") or 0)
    gold_grams = (amount / gold_rate).quantize(Decimal("0.001")) if gold_rate > 0 else Decimal("0.000")

    next_no = enrollment.paid_months + 1
    paid_date = data.get("paidDate") or _today_str()
    payment_mode = data.get("paymentMode") or "Cash"
    receipt_no = data.get("receiptNumber") or make_code("SCHRCP")
    SchemeInstallment.objects.create(
        enrollment=enrollment,
        installment_number=next_no,
        paid_date=paid_date,
        amount=amount,
        gold_rate_per_gram=gold_rate,
        gold_grams=gold_grams,
        payment_mode=payment_mode,
        receipt_number=receipt_no,
        notes=data.get("notes") or "",
    )

    from karigar.models import PartyLedgerEntry
    raw_pid = str(data.get("partnerId") or "").strip()
    led_extra = {"schemeEnrollmentId": str(enrollment.pk), "enrollmentNumber": enrollment.enrollment_number}
    if raw_pid:
        led_extra["partnerId"] = raw_pid
    PartyLedgerEntry.objects.create(
        voucher_no=receipt_no,
        entry_date=str(paid_date)[:10],
        party_name=enrollment.customer_name,
        party_type="SAVING_SCHEME",
        category="SCHEME_INSTALLMENT",
        transaction_type="CREDIT",
        amount=amount,
        payment_mode=payment_mode,
        description=f"Saving scheme {enrollment.enrollment_number} installment #{next_no}",
        extra=led_extra,
    )
    if raw_pid:
        from accounting.services.partners import record_partner_cashflow
        record_partner_cashflow(
            raw_pid, "PERSONAL_COLLECTION", amount, str(paid_date)[:10],
            f"Scheme {enrollment.enrollment_number} inst #{next_no} ({enrollment.customer_name})",
            extra={"schemeEnrollmentId": str(enrollment.pk), "paymentMode": payment_mode},
        )

    enrollment.paid_months = next_no
    enrollment.total_paid_amount += amount
    enrollment.accumulated_gold_grams += gold_grams
    if enrollment.paid_months >= enrollment.plan.duration_months:
        enrollment.status = "MATURED"
        enrollment.bonus_amount = (enrollment.monthly_amount * enrollment.plan.bonus_months).quantize(Decimal("0.01"))
    enrollment.save(update_fields=["paid_months", "total_paid_amount", "accumulated_gold_grams", "status", "bonus_amount", "updated_at"])
    return SchemeEnrollmentSerializer(enrollment).data


@transaction.atomic
def redeem_scheme_enrollment(enrollment_pk, payload):
    enrollment = SchemeEnrollment.objects.active().select_for_update().filter(pk=int(enrollment_pk)).first() if str(enrollment_pk).isdigit() else None
    if not enrollment:
        return None
    if enrollment.status == "REDEEMED":
        raise ValueError("This scheme enrollment is already redeemed.")
    data = dict(payload or {})
    invoice_id = str(data.get("invoiceId") or data.get("invoiceNumber") or "").strip()
    if enrollment.status != "MATURED" and not data.get("allowEarlyRedemption"):
        # Early closure forfeits bonus if months < plan duration
        enrollment.bonus_amount = Decimal("0.00")
    enrollment.status = "REDEEMED"
    enrollment.redeemed_invoice_id = invoice_id
    enrollment.save(update_fields=["status", "bonus_amount", "redeemed_invoice_id", "updated_at"])
    return SchemeEnrollmentSerializer(enrollment).data


def compute_staff_commissions(month_prefix=None):
    month = (month_prefix or _today_str()[:7]).strip()
    staff_rows = list(SalesStaff.objects.active())
    attendance_rows = list(StaffAttendance.objects.active().filter(attendance_date__startswith=month))
    invoices = list(TaxInvoice.objects.active().filter(invoice_date__startswith=month))

    att_by_staff = {}
    for row in attendance_rows:
        bucket = att_by_staff.setdefault(str(row.staff_id), {"present": 0, "halfDay": 0, "absent": 0, "leave": 0})
        status = str(row.status or "PRESENT").upper()
        if status == "PRESENT":
            bucket["present"] += 1
        elif status == "HALF_DAY":
            bucket["halfDay"] += 1
        elif status == "ABSENT":
            bucket["absent"] += 1
        else:
            bucket["leave"] += 1

    sales_by_staff = {}
    for inv in invoices:
        meta = inv.metadata or {}
        sid = str(meta.get("salespersonId") or "").strip()
        sname = str(meta.get("salespersonName") or "").strip().lower()
        key = sid or sname
        if not key:
            continue
        bucket = sales_by_staff.setdefault(key, {"totalSales": 0.0, "goldSales": 0.0, "diamondSales": 0.0, "solitaireSales": 0.0, "invoiceCount": 0})
        bucket["totalSales"] += float(inv.total_amount or 0)
        bucket["invoiceCount"] += 1
        for it in (inv.items or []):
            if it.get("returned"):
                continue
            amt = float(it.get("totalAmount") or it.get("amount") or 0)
            stone_type = str(it.get("stoneType") or "").lower()
            dia_cts = float(it.get("diamondCarats") or it.get("diamondWeight") or 0)
            cat = str(it.get("category") or "").lower()
            if "solitaire" in cat:
                bucket["solitaireSales"] += amt
            elif dia_cts > 0 or ("diamond" in stone_type or "lab" in stone_type or "moissanite" in stone_type):
                bucket["diamondSales"] += amt
            else:
                bucket["goldSales"] += amt

    report = []
    for member in staff_rows:
        sid = str(member.pk)
        sname = member.name.strip().lower()
        sales = sales_by_staff.get(sid) or sales_by_staff.get(sname) or {"totalSales": 0.0, "goldSales": 0.0, "diamondSales": 0.0, "solitaireSales": 0.0, "invoiceCount": 0}
        # If salesperson split wasn't populated at item level, classify under goldSales
        if sales["totalSales"] > 0 and (sales["goldSales"] + sales["diamondSales"] + sales["solitaireSales"]) == 0:
            sales["goldSales"] = sales["totalSales"]
        commission = (
            sales["goldSales"] * float(member.commission_gold_pct) / 100.0
            + sales["diamondSales"] * float(member.commission_diamond_pct) / 100.0
            + sales["solitaireSales"] * float(member.commission_solitaire_pct) / 100.0
        )
        target = float(member.monthly_target or 0)
        att = att_by_staff.get(sid, {"present": 0, "halfDay": 0, "absent": 0, "leave": 0})
        report.append({
            **SalesStaffSerializer(member).data,
            "month": month,
            "invoiceCount": sales["invoiceCount"],
            "totalSales": round(sales["totalSales"], 2),
            "goldSales": round(sales["goldSales"], 2),
            "diamondSales": round(sales["diamondSales"], 2),
            "solitaireSales": round(sales["solitaireSales"], 2),
            "commissionEarned": round(commission, 2),
            "targetAttainmentPct": round((sales["totalSales"] / target * 100.0), 1) if target > 0 else 0.0,
            "attendance": att,
        })
    return {"month": month, "staff": report, "attendanceLogs": StaffAttendanceSerializer(attendance_rows, many=True).data}


def dispatch_notification(payload):
    ensure_default_crm_masters()
    data = dict(payload or {})
    channel = str(data.get("channel") or "WHATSAPP").upper()
    recipient_name = (data.get("recipientName") or "Valued Client").strip()
    recipient_contact = (data.get("recipientContact") or "").strip()
    trigger_event = str(data.get("triggerEvent") or "CUSTOM").upper()
    variables = data.get("variables") or {}
    variables.setdefault("customerName", recipient_name)
    variables.setdefault("reference", data.get("reference") or "")
    variables.setdefault("amount", data.get("amount") or "")

    template_id = data.get("templateId")
    tpl = NotificationTemplate.objects.active().filter(pk=int(template_id)).first() if str(template_id).isdigit() else None
    raw_subject = data.get("subject") or (tpl.subject if tpl else "")
    raw_body = data.get("messageBody") or (tpl.body_template if tpl else "")
    if not raw_body.strip():
        raise ValueError("Notification message text is required.")

    rendered_subject = raw_subject
    rendered_body = raw_body
    for k, v in variables.items():
        rendered_subject = rendered_subject.replace(f"{{{{{k}}}}}", str(v or ""))
        rendered_body = rendered_body.replace(f"{{{{{k}}}}}", str(v or ""))

    digits = "".join(ch for ch in recipient_contact if ch.isdigit())
    if len(digits) == 10:
        digits = f"91{digits}"
    if channel == "WHATSAPP":
        share_url = f"https://wa.me/{digits}?text={quote(rendered_body)}" if digits else f"https://wa.me/?text={quote(rendered_body)}"
    elif channel == "EMAIL" and recipient_contact:
        share_url = f"mailto:{recipient_contact}?subject={quote(rendered_subject)}&body={quote(rendered_body)}"
    elif channel == "SMS" and digits:
        share_url = f"sms:{digits}?body={quote(rendered_body)}"
    else:
        share_url = ""

    status = "LOGGED"
    try:
        from core.services.settings import get_settings_data
        integrations = (get_settings_data().get("integrations") or {})
        if channel == "EMAIL" and recipient_contact and integrations.get("smtpHost") and integrations.get("smtpUser"):
            from django.core.mail import get_connection, send_mail
            conn = get_connection(
                host=integrations.get("smtpHost"),
                port=int(integrations.get("smtpPort") or 587),
                username=integrations.get("smtpUser"),
                password=integrations.get("smtpPassword") or "",
                use_tls=bool(integrations.get("smtpUseTls", True)),
            )
            send_mail(rendered_subject or "Jewellery Notification", rendered_body, integrations.get("smtpFrom") or integrations.get("smtpUser"), [recipient_contact], connection=conn)
            status = "SENT"
        elif channel == "WHATSAPP" and digits and integrations.get("whatsappWebhookUrl"):
            import requests
            headers = {}
            if integrations.get("whatsappToken"):
                headers["Authorization"] = f"Bearer {integrations.get('whatsappToken')}"
            resp = requests.post(integrations.get("whatsappWebhookUrl"), json={"to": digits, "message": rendered_body, "recipientName": recipient_name}, headers=headers, timeout=5)
            if resp.ok:
                status = "SENT"
        elif channel == "SMS" and digits and integrations.get("smsWebhookUrl"):
            import requests
            headers = {}
            if integrations.get("smsApiKey"):
                headers["Authorization"] = f"Bearer {integrations.get('smsApiKey')}"
            resp = requests.post(integrations.get("smsWebhookUrl"), json={"to": digits, "message": rendered_body, "recipientName": recipient_name}, headers=headers, timeout=5)
            if resp.ok:
                status = "SENT"
    except Exception:
        status = "LOGGED"

    log = NotificationLog.objects.create(
        channel=channel,
        recipient_name=recipient_name,
        recipient_contact=recipient_contact,
        trigger_event=trigger_event,
        subject=rendered_subject,
        message_body=rendered_body,
        status=status,
        share_url=share_url,
        reference=data.get("reference") or "",
    )
    return NotificationLogSerializer(log).data


@transaction.atomic
def create_rate_booking(payload):
    data = dict(payload or {})
    customer_id = data.get("customerId")
    customer = CustomerProfile.objects.active().filter(pk=int(customer_id)).first() if str(customer_id).isdigit() else None
    customer_name = (data.get("customerName") or (customer.name if customer else "")).strip()
    if not customer_name:
        raise ValueError("Customer name is required for Bhav Bandhan booking.")
    rate = _dec(data.get("lockedRatePerGram") or 0)
    advance = _dec(data.get("advanceAmount") or 0)
    if rate <= 0 or advance <= 0:
        raise ValueError("Locked gold rate and advance amount must both be greater than zero.")
    booked_grams = (advance / rate).quantize(Decimal("0.001"))
    booking = CustomerRateBooking.objects.create(
        booking_number=data.get("bookingNumber") or make_code("BHAV"),
        booking_date=data.get("bookingDate") or _today_str(),
        customer=customer,
        customer_name=customer_name,
        customer_phone=data.get("customerPhone") or (customer.phone if customer else ""),
        purity=data.get("purity") or "22K",
        locked_rate_per_gram=rate,
        advance_amount=advance,
        booked_gold_grams=booked_grams,
        expiry_date=data.get("expiryDate") or "",
        payment_mode=data.get("paymentMode") or "Bank Transfer",
        notes=data.get("notes") or "",
    )
    from karigar.models import PartyLedgerEntry
    raw_pid = str(data.get("partnerId") or "").strip()
    led_extra = {"rateBookingId": str(booking.pk), "bookingNumber": booking.booking_number}
    if raw_pid:
        led_extra["partnerId"] = raw_pid
    PartyLedgerEntry.objects.create(
        voucher_no=booking.booking_number,
        entry_date=str(booking.booking_date)[:10],
        party_name=customer_name,
        party_type="RATE_BOOKING",
        category="RATE_BOOKING_ADVANCE",
        transaction_type="CREDIT",
        amount=advance,
        payment_mode=booking.payment_mode,
        description=f"Rate lock {booking.booking_number} ({booked_grams:.3f}g {booking.purity} @ ₹{rate}/g)",
        extra=led_extra,
    )
    if raw_pid:
        from accounting.services.partners import record_partner_cashflow
        record_partner_cashflow(
            raw_pid, "PERSONAL_COLLECTION", advance, str(booking.booking_date)[:10],
            f"Rate lock {booking.booking_number} ({customer_name})",
            extra={"rateBookingId": str(booking.pk), "paymentMode": booking.payment_mode},
        )
    return CustomerRateBookingSerializer(booking).data


@transaction.atomic
def settle_rate_booking(booking_pk, payload):
    booking = CustomerRateBooking.objects.active().select_for_update().filter(pk=int(booking_pk)).first() if str(booking_pk).isdigit() else None
    if not booking:
        return None
    data = dict(payload or {})
    next_status = str(data.get("status") or "SETTLED").upper()
    if next_status not in ("SETTLED", "CANCELLED"):
        next_status = "SETTLED"
    if booking.status == next_status:
        raise ValueError(f"Booking is already {next_status.lower()}.")
    was_active = booking.status == "ACTIVE"
    booking.status = next_status
    if next_status == "SETTLED":
        booking.settled_invoice_id = str(data.get("invoiceNumber") or data.get("invoiceId") or "")
    booking.save(update_fields=["status", "settled_invoice_id", "updated_at"])
    if next_status == "CANCELLED" and was_active and float(booking.advance_amount or 0) > 0:
        from karigar.models import PartyLedgerEntry
        refund_mode = str(data.get("refundMode") or booking.payment_mode or "Bank Transfer").strip() or "Bank Transfer"
        refund_date = str(data.get("cancelDate") or _today_str())[:10]
        PartyLedgerEntry.objects.create(
            voucher_no=make_code("BRF"),
            entry_date=refund_date,
            party_name=booking.customer_name,
            party_type="RATE_BOOKING",
            category="RATE_BOOKING_REFUND",
            transaction_type="DEBIT",
            amount=booking.advance_amount,
            payment_mode=refund_mode,
            description=f"Rate lock {booking.booking_number} cancelled & refunded",
            extra={"rateBookingId": str(booking.pk), "bookingNumber": booking.booking_number},
        )
    return CustomerRateBookingSerializer(booking).data


@transaction.atomic
def generate_monthly_payroll(month_prefix=None, working_days=26, pf_pct=0, esic_pct=0, professional_tax=0):
    from karigar.models import UpadEntry

    month = (month_prefix or _today_str()[:7]).strip()
    w_days = max(1, int(working_days or 26))
    pf_rate = max(Decimal("0"), _dec(pf_pct or 0))
    esic_rate = max(Decimal("0"), _dec(esic_pct or 0))
    pt_flat = max(Decimal("0"), _dec(professional_tax or 0))
    comm_data = compute_staff_commissions(month)
    upads = list(UpadEntry.objects.active().filter(settled=False))

    runs = []
    for member in comm_data["staff"]:
        staff_obj = SalesStaff.objects.active().filter(pk=int(member["id"])).first()
        if not staff_obj:
            continue
        att = member.get("attendance") or {}
        present_eq = Decimal(str(att.get("present", 0))) + (Decimal("0.5") * Decimal(str(att.get("halfDay", 0))))
        # Default full month attendance if attendance hasn't been logged yet so payroll remains usable immediately
        if present_eq == 0 and att.get("absent", 0) == 0 and att.get("leave", 0) == 0:
            present_eq = Decimal(str(w_days))
        ratio = min(Decimal("1.0"), present_eq / Decimal(str(w_days)))
        base_earned = (Decimal(str(member["baseSalary"] or 0)) * ratio).quantize(Decimal("0.01"))
        commission = Decimal(str(member["commissionEarned"] or 0)).quantize(Decimal("0.01"))
        pf_amt = (base_earned * pf_rate / Decimal("100")).quantize(Decimal("0.01"))
        esic_amt = (base_earned * esic_rate / Decimal("100")).quantize(Decimal("0.01"))
        pt_amt = pt_flat if base_earned > 0 else Decimal("0.00")
        statutory_total = pf_amt + esic_amt + pt_amt
        staff_upad = sum(
            Decimal(str(u.amount or 0))
            for u in upads
            if (u.person_name or "").strip().lower() == staff_obj.name.strip().lower()
        )
        net_payable = max(Decimal("0.00"), base_earned + commission - staff_upad - statutory_total)
        note_parts = []
        if pf_amt > 0:
            note_parts.append(f"PF({pf_rate}%): Rs {pf_amt}")
        if esic_amt > 0:
            note_parts.append(f"ESIC({esic_rate}%): Rs {esic_amt}")
        if pt_amt > 0:
            note_parts.append(f"PT: Rs {pt_amt}")
        run_notes = " | ".join(note_parts)

        existing = StaffPayrollRun.objects.active().filter(staff=staff_obj, payroll_month=month).first()
        if existing and existing.status == "PAID":
            runs.append(existing)
            continue
        run, _ = StaffPayrollRun.objects.update_or_create(
            staff=staff_obj,
            payroll_month=month,
            defaults={
                "working_days": w_days,
                "present_days": present_eq,
                "base_salary_earned": base_earned,
                "commission_earned": commission,
                "upad_deduction": staff_upad + statutory_total,
                "bonus_amount": Decimal("0.00"),
                "net_payable": net_payable,
                "notes": run_notes,
                "status": "GENERATED",
                "is_active": True,
            },
        )
        runs.append(run)
    return StaffPayrollRunSerializer(runs, many=True).data


@transaction.atomic
def pay_payroll_run(payroll_pk, payload):
    from datetime import date as py_date
    from accounting.models import Expense
    from karigar.models import UpadEntry

    run = StaffPayrollRun.objects.active().select_for_update().filter(pk=int(payroll_pk)).first() if str(payroll_pk).isdigit() else None
    if not run:
        return None
    if run.status == "PAID":
        raise ValueError("Payroll has already been paid.")
    data = dict(payload or {})
    mode = data.get("paymentMode") or run.payment_mode or "Bank Transfer"
    exp = Expense.objects.create(
        title=f"Salary & Commission ({run.payroll_month}) - {run.staff.name}",
        category="Salaries",
        amount=run.net_payable,
        expense_date=py_date.today(),
        payment_mode=mode,
        paid_to=run.staff.name,
        notes=f"Base ₹{run.base_salary_earned} + Comm ₹{run.commission_earned} - Upad ₹{run.upad_deduction}",
    )
    if run.upad_deduction > 0:
        UpadEntry.objects.active().filter(settled=False, person_name__iexact=run.staff.name).update(settled=True)
    run.status = "PAID"
    run.payment_mode = mode
    run.paid_date = _today_str()
    run.expense_id = str(exp.pk)
    run.save(update_fields=["status", "payment_mode", "paid_date", "expense_id", "updated_at"])
    return StaffPayrollRunSerializer(run).data
