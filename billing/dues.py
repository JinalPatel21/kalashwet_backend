"""Customer dues and payment reminders (#9).

* One row per customer with every bill that still has money due (bills are
  grouped by mobile number, or by name when a bill has no mobile).
* Due amounts use the same rule as everywhere else (lifecycle.amount_due):
  bill total less credit notes, less money kept (paid less refunded).
* Reminders go out through the normal notification desk (WhatsApp / SMS /
  e-mail): sent by the API when one is set up in Settings, otherwise a ready
  WhatsApp link opens on the counter PC. Every reminder is logged.
* Staff can note a promised payment date; a broken promise shows up again.
* "Remind today" = no promise (or a broken one) and no reminder in the last
  ``dues.remindEveryDays`` days (Settings, default 7).
"""
from datetime import date, timedelta

from django.db import transaction
from rest_framework import serializers

from billing.lifecycle import amount_due, is_cancelled
from billing.models import TaxInvoice
from core.base import now_iso

TEMPLATE_CODE = "PAYMENT_DUE"
DEFAULT_TEMPLATE = (
    "Namaste {{customerName}}, a gentle reminder from {{shopName}}: Rs.{{amount}} is pending on "
    "bill {{bills}}. Kindly pay at your convenience. For any query call {{shopPhone}}. Thank you."
)


def _digits(phone):
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


def customer_key(name, phone):
    digits = _digits(phone)
    if len(digits) == 10:
        return f"p{digits}"
    return "n" + " ".join(str(name or "Walk-in customer").lower().split())


def _parse_day(value):
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _bucket(days):
    if days <= 30:
        return "0-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    return "90+"


def dues_settings():
    from core.services.settings import get_settings_data

    cfg = get_settings_data().get("dues") or {}
    try:
        every = max(1, int(cfg.get("remindEveryDays") or 7))
    except (TypeError, ValueError):
        every = 7
    try:
        grace = max(0, int(cfg.get("graceDays") or 0))
    except (TypeError, ValueError):
        grace = 0
    return {"remindEveryDays": every, "graceDays": grace}


def _profiles():
    """Mobile and e-mail from the CRM, for bills saved without a mobile number."""
    from crm.models import CustomerProfile

    by_phone, by_name = {}, {}
    for p in CustomerProfile.objects.active().only("id", "name", "phone", "email"):
        if len(_digits(p.phone)) == 10:
            by_phone.setdefault(_digits(p.phone), p)
        by_name.setdefault(" ".join(p.name.lower().split()), []).append(p)
    return by_phone, by_name


def _open_bills(day=None):
    """Bills and unbilled orders with money due; with day (a past date) as it stood at the end of that day."""
    from orders.models import ManufacturingOrder

    if day is not None:
        from reports.services.as_of import _bill_money_history, booked_on, invoice_due_as_of

        history = _bill_money_history()
        billed_orders = set()
        for inv in TaxInvoice.objects.all().order_by("invoice_date", "id"):
            due = invoice_due_as_of(inv, day, history)
            if due is not None:
                if inv.order_id:
                    billed_orders.add(inv.order_id)
                if due > 0.5:
                    yield {"kind": "BILL", "obj": inv, "id": str(inv.pk), "number": inv.invoice_number,
                           "date": inv.invoice_date, "customerName": inv.customer_name,
                           "customerPhone": inv.customer_phone, "total": float(inv.total_amount),
                           "due": due, "metadata": inv.metadata or {}}
        for ord_obj in ManufacturingOrder.objects.active().exclude(status="CANCELLED").order_by("order_date", "id"):
            if ord_obj.pk in billed_orders:
                continue
            b_dt = booked_on(ord_obj)
            if b_dt and b_dt > day:
                continue
            due = max(0.0, float(ord_obj.balance_due or 0))
            if due > 0.5:
                yield {"kind": "ORDER", "obj": ord_obj, "id": f"order-{ord_obj.pk}",
                       "number": f"{ord_obj.order_number} (Order)", "date": ord_obj.order_date,
                       "customerName": ord_obj.customer_name, "customerPhone": ord_obj.customer_phone,
                       "total": float(ord_obj.total_amount), "due": due, "metadata": ord_obj.metadata or {}}
        return

    billed_order_ids = set(
        TaxInvoice.objects.active().exclude(status="CANCELLED").exclude(order_id=None).values_list("order_id", flat=True)
    )
    for inv in TaxInvoice.objects.active().order_by("invoice_date", "id"):
        if is_cancelled(inv):
            continue
        due = amount_due(inv)
        if due > 0.5:
            yield {"kind": "BILL", "obj": inv, "id": str(inv.pk), "number": inv.invoice_number,
                   "date": inv.invoice_date, "customerName": inv.customer_name,
                   "customerPhone": inv.customer_phone, "total": float(inv.total_amount),
                   "due": due, "metadata": inv.metadata or {}}
    for ord_obj in ManufacturingOrder.objects.active().exclude(status="CANCELLED").order_by("order_date", "id"):
        if ord_obj.pk in billed_order_ids:
            continue
        due = max(0.0, float(ord_obj.balance_due or 0))
        if due > 0.5:
            yield {"kind": "ORDER", "obj": ord_obj, "id": f"order-{ord_obj.pk}",
                   "number": f"{ord_obj.order_number} (Order)", "date": ord_obj.order_date,
                   "customerName": ord_obj.customer_name, "customerPhone": ord_obj.customer_phone,
                   "total": float(ord_obj.total_amount), "due": due, "metadata": ord_obj.metadata or {}}


def customer_dues(query=None):
    from reports.services.as_of import parse_day

    query = query or {}
    as_of_day = parse_day(query.get("asOf"))  # past day from the top-bar date, else None
    today = as_of_day or date.today()
    cfg = dues_settings()
    by_phone, by_name = _profiles()
    rows = {}
    for doc in _open_bills(as_of_day):
        key = customer_key(doc["customerName"], doc["customerPhone"])
        bill_day = _parse_day(doc["date"])
        days = max(0, (today - bill_day).days) if bill_day else 0
        follow = doc["metadata"].get("dueFollowUp") or {}
        row = rows.get(key)
        if row is None:
            phone = _digits(doc["customerPhone"])
            profile = by_phone.get(phone) if phone else None
            if profile is None:
                same_name = by_name.get(" ".join(str(doc["customerName"] or "").lower().split())) or []
                profile = same_name[0] if len(same_name) == 1 else None
            if profile is not None and len(phone) != 10:
                phone = _digits(profile.phone)
            row = rows[key] = {
                "key": key, "customerName": doc["customerName"] or "Walk-in customer",
                "phone": phone if len(phone) == 10 else "", "email": profile.email if profile else "",
                "customerId": str(profile.pk) if profile else "",
                "totalDue": 0.0, "billCount": 0, "oldestDays": 0, "bills": [],
                "promiseDate": "", "promiseNote": "", "lastReminderAt": "", "lastReminderChannel": "",
                "reminderCount": 0,
            }
        row["totalDue"] += float(doc["due"])
        row["billCount"] += 1
        row["oldestDays"] = max(row["oldestDays"], days)
        row["bills"].append({
            "id": doc["id"], "kind": doc["kind"], "invoiceNumber": doc["number"],
            "date": doc["date"], "total": doc["total"], "due": round(float(doc["due"]), 2), "days": days,
        })
        # Follow-up notes are saved on each open bill; show the latest.
        if (follow.get("updatedAt") or "") > (row.get("_noteAt") or ""):
            row["_noteAt"] = follow.get("updatedAt") or ""
            row["promiseDate"] = follow.get("promiseDate") or ""
            row["promiseNote"] = follow.get("note") or ""
        if (follow.get("lastReminderAt") or "") > row["lastReminderAt"]:
            row["lastReminderAt"] = follow["lastReminderAt"]
            row["lastReminderChannel"] = follow.get("lastChannel") or ""
        row["reminderCount"] = max(row["reminderCount"], int(follow.get("reminderCount") or 0))

    result = []
    for row in rows.values():
        row.pop("_noteAt", None)
        row["totalDue"] = round(row["totalDue"], 2)
        row["bucket"] = _bucket(row["oldestDays"])
        promise = _parse_day(row["promiseDate"])
        last = _parse_day(row["lastReminderAt"])
        if promise and promise >= today:
            status = "PROMISED"
        elif row["oldestDays"] < cfg["graceDays"]:
            status = "NOT_YET"
        elif last and (today - last).days < cfg["remindEveryDays"] and not (promise and last <= promise):
            status = "REMINDED"
        else:
            status = "PROMISE_BROKEN" if promise else "REMIND_TODAY"
        row["status"] = status
        row["nextReminderOn"] = (
            row["promiseDate"] if status == "PROMISED" else
            (last + timedelta(days=cfg["remindEveryDays"])).isoformat() if status == "REMINDED" and last else
            today.isoformat())
        result.append(row)

    search = str(query.get("search") or "").strip().lower()
    if search:
        result = [r for r in result if search in r["customerName"].lower() or search in r["phone"]
                  or any(search in b["invoiceNumber"].lower() for b in r["bills"])]
    result.sort(key=lambda r: (-r["totalDue"]))
    buckets = {k: 0.0 for k in ("0-30", "31-60", "61-90", "90+")}
    for r in result:
        for b in r["bills"]:
            buckets[_bucket(b["days"])] += b["due"]
    return {
        "customers": result,
        "summary": {
            "totalDue": round(sum(r["totalDue"] for r in result), 2),
            "customerCount": len(result),
            "billCount": sum(r["billCount"] for r in result),
            "remindToday": sum(1 for r in result if r["status"] in ("REMIND_TODAY", "PROMISE_BROKEN")),
            "brokenPromises": sum(1 for r in result if r["status"] == "PROMISE_BROKEN"),
            "promised": sum(1 for r in result if r["status"] == "PROMISED"),
            "buckets": {k: round(v, 2) for k, v in buckets.items()},
        },
        "settings": cfg,
        "asOf": as_of_day.isoformat() if as_of_day else "",
        "template": reminder_template(),
    }


def _row_for(key):
    row = next((r for r in customer_dues()["customers"] if r["key"] == key), None)
    if row is None:
        raise serializers.ValidationError({"key": "This customer has no money due any more."})
    return row


# ------------------------------------------------------------- reminders ----

def reminder_template():
    from crm.models import NotificationTemplate

    tpl = NotificationTemplate.objects.active().filter(code=TEMPLATE_CODE).first()
    if tpl is None:
        tpl, _ = NotificationTemplate.objects.get_or_create(code=TEMPLATE_CODE, defaults={
            "title": "Payment Due Reminder", "channel": "WHATSAPP", "trigger_event": "PAYMENT_REMINDER",
            "subject": "Payment reminder {{bills}}", "body_template": DEFAULT_TEMPLATE})
    return {"id": str(tpl.pk), "subject": tpl.subject, "body": tpl.body_template}


def reminder_text(row, body=None):
    from core.services.settings import get_settings_data

    company = get_settings_data().get("company") or {}
    values = {
        "customerName": row["customerName"], "amount": f"{row['totalDue']:,.0f}",
        "bills": ", ".join(b["invoiceNumber"] for b in row["bills"]),
        "shopName": company.get("displayName") or company.get("legalName") or "our showroom",
        "shopPhone": company.get("phone") or "",
        "oldestDays": str(row["oldestDays"]),
    }
    text = body if body is not None else reminder_template()["body"]
    for k, v in values.items():
        text = text.replace(f"{{{{{k}}}}}", str(v))
    return text, values


def _mark_bills(row, changes):
    from orders.models import ManufacturingOrder

    bill_ids = [int(b["id"]) for b in row["bills"] if str(b["id"]).isdigit()]
    order_ids = [int(str(b["id"])[6:]) for b in row["bills"] if str(b["id"]).startswith("order-") and str(b["id"])[6:].isdigit()]
    stamp = now_iso()
    with transaction.atomic():
        for inv in TaxInvoice.objects.select_for_update().filter(pk__in=bill_ids):
            meta = dict(inv.metadata or {})
            follow = dict(meta.get("dueFollowUp") or {})
            follow.update(changes(follow, stamp))
            meta["dueFollowUp"] = follow
            inv.metadata = meta
            inv.save(update_fields=["metadata", "updated_at"])
        for ord_obj in ManufacturingOrder.objects.select_for_update().filter(pk__in=order_ids):
            meta = dict(ord_obj.metadata or {})
            follow = dict(meta.get("dueFollowUp") or {})
            follow.update(changes(follow, stamp))
            meta["dueFollowUp"] = follow
            ord_obj.metadata = meta
            ord_obj.save(update_fields=["metadata", "updated_at"])


def send_reminder(data):
    """Send (or prepare) one payment reminder; returns the log with its WhatsApp / SMS link."""
    from crm.services import dispatch_notification

    row = _row_for(str(data.get("key") or ""))
    channel = str(data.get("channel") or "WHATSAPP").upper()
    if channel not in ("WHATSAPP", "SMS", "EMAIL"):
        raise serializers.ValidationError({"channel": "Choose WhatsApp, SMS or E-mail."})
    contact = row["email"] if channel == "EMAIL" else row["phone"]
    contact = str(data.get("contact") or contact or "").strip()
    if not contact:
        raise serializers.ValidationError({"contact": "This customer has no mobile number / e-mail. Add it first."})
    custom = str(data.get("messageBody") or "").strip()
    text, values = reminder_text(row, custom or None)
    try:
        log = dispatch_notification({
            "channel": channel, "recipientName": row["customerName"], "recipientContact": contact,
            "triggerEvent": "PAYMENT_REMINDER", "reference": values["bills"][:120], "amount": values["amount"],
            "subject": f"Payment reminder - {values['shopName']}", "messageBody": text,
        })
    except ValueError as exc:
        raise serializers.ValidationError({"messageBody": str(exc)})

    def changes(follow, stamp):
        return {"lastReminderAt": stamp, "lastChannel": channel,
                "reminderCount": int(follow.get("reminderCount") or 0) + 1}

    _mark_bills(row, changes)
    return {**log, "customerKey": row["key"], "sentByApi": log.get("status") == "SENT"}


def send_reminders(data):
    """Several customers at once. Only API sending makes sense in bulk; links are returned to open one by one."""
    keys = [str(k) for k in (data.get("keys") or []) if k]
    if not keys:
        raise serializers.ValidationError({"keys": "Choose at least one customer."})
    results = []
    for key in keys[:200]:
        try:
            results.append({"key": key, "ok": True, **send_reminder({**data, "key": key})})
        except serializers.ValidationError as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"error": exc.detail}
            message = next(iter(detail.values()))
            results.append({"key": key, "ok": False, "error": str(message[0] if isinstance(message, list) else message)})
    return {"results": results, "sent": sum(1 for r in results if r.get("sentByApi")),
            "prepared": sum(1 for r in results if r["ok"] and not r.get("sentByApi")),
            "failed": sum(1 for r in results if not r["ok"])}


def save_follow_up(data):
    """Promised payment date and a note (e.g. 'will pay after Diwali')."""
    row = _row_for(str(data.get("key") or ""))
    promise = str(data.get("promiseDate") or "").strip()[:10]
    if promise and _parse_day(promise) is None:
        raise serializers.ValidationError({"promiseDate": "Enter a valid date."})
    note = str(data.get("note") or "").strip()[:300]

    def changes(follow, stamp):
        return {"promiseDate": promise, "note": note, "updatedAt": stamp}

    _mark_bills(row, changes)
    return _row_for(row["key"])


def collect_payment(data):
    """Money received against a due bill, straight from the dues list.

    Same as Billing desk -> Advance (+): the bill's paid amount goes up by
    the amount, its status becomes PARTIAL / PAID, and the money is posted
    to the Daily Cashbook in the chosen mode.
    """
    from decimal import Decimal, InvalidOperation

    from billing.serializers import TaxInvoiceSerializer
    from billing.services import find_invoice
    from core.base import make_code
    from karigar.models import PartyLedgerEntry
    from orders.models import ManufacturingOrder

    raw_id = str(data.get("invoiceId") or data.get("invoiceNumber") or "")
    try:
        amount = Decimal(str(data.get("amount") or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        amount = Decimal("0")
    if amount <= 0:
        raise serializers.ValidationError({"amount": "Enter the amount received."})
    mode = str(data.get("paymentMode") or "Cash").strip() or "Cash"
    reference = str(data.get("reference") or "").strip()

    if raw_id.startswith("order-") and raw_id[6:].isdigit():
        ord_obj = ManufacturingOrder.objects.active().filter(pk=int(raw_id[6:])).first()
        if not ord_obj or ord_obj.status == "CANCELLED":
            raise serializers.ValidationError({"invoiceId": "Order not found."})
        due = Decimal(str(ord_obj.balance_due or 0))
        if amount > due + Decimal("0.5"):
            raise serializers.ValidationError({"amount": f"Only Rs.{due:,.2f} is due on {ord_obj.order_number}."})
        with transaction.atomic():
            ord_obj = ManufacturingOrder.objects.select_for_update().get(pk=ord_obj.pk)
            payments = list(ord_obj.payments or [])
            payments.append({"id": make_code("pay"), "amount": float(amount), "date": date.today().isoformat(),
                             "mode": mode, "reference": reference})
            ord_obj.payments = payments
            ord_obj.paid_amount = Decimal(str(ord_obj.paid_amount or 0)) + amount
            ord_obj.balance_due = max(Decimal("0.00"), Decimal(str(ord_obj.total_amount or 0)) - ord_obj.paid_amount - Decimal(str(ord_obj.old_gold_adjustment or 0)))
            ord_obj.save(update_fields=["payments", "paid_amount", "balance_due", "updated_at"])
            PartyLedgerEntry.objects.create(
                voucher_no=make_code("LED"), entry_date=date.today().isoformat(), transaction_type="CREDIT",
                amount=amount, category="ORDER_PAYMENT", party_name=ord_obj.customer_name or "Customer",
                party_type="CUSTOMER", description=f"Payment collected for {ord_obj.order_number}",
                order_id=str(ord_obj.pk), payment_mode=mode, notes=reference,
            )
        return {"invoiceNumber": ord_obj.order_number, "received": float(amount),
                "due": float(ord_obj.balance_due), "paymentStatus": "PAID" if ord_obj.balance_due <= Decimal("0.5") else "PARTIAL"}

    invoice = find_invoice(raw_id)
    if not invoice or not invoice.is_active or is_cancelled(invoice):
        raise serializers.ValidationError({"invoiceId": "Bill not found."})
    due = amount_due(invoice)
    if amount > due + Decimal("0.5"):
        raise serializers.ValidationError({"amount": f"Only Rs.{due:,.2f} is due on {invoice.invoice_number}."})
    payload = {"advancePaid": float(Decimal(str(invoice.paid_amount or 0)) + amount), "paymentMode": mode}
    reference = str(data.get("reference") or "").strip()
    if reference:
        payload["lastPaymentReference"] = reference
    serializer = TaxInvoiceSerializer(invoice, data=payload, partial=True)
    serializer.is_valid(raise_exception=True)
    with transaction.atomic():
        updated = serializer.save()
    left = amount_due(updated)
    return {
        "invoiceNumber": updated.invoice_number,
        "received": float(amount),
        "due": float(left),
        "paymentStatus": updated.payment_status,
    }


def cheque_bounced(data):
    """A cheque taken on a bill bounced: the money is taken back out and is due again.

    The bill's paid amount goes down by the cheque amount, a reversal row
    leaves the bank side of the cashbook, the bill shows PARTIAL / UNPAID
    again (so it is back in Customer Dues) and the bounce is noted on the bill.
    """
    from decimal import Decimal, InvalidOperation

    from billing import posting
    from billing.services import find_invoice

    invoice = find_invoice(str(data.get("invoiceId") or data.get("invoiceNumber") or ""))
    if not invoice or not invoice.is_active or is_cancelled(invoice):
        raise serializers.ValidationError({"invoiceId": "Bill not found."})
    try:
        amount = Decimal(str(data.get("amount") or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        amount = Decimal("0")
    paid = Decimal(str(invoice.paid_amount or 0))
    if amount <= 0:
        raise serializers.ValidationError({"amount": "Enter the cheque amount."})
    if amount > paid:
        raise serializers.ValidationError({"amount": f"Only Rs.{paid:,.2f} has been received on {invoice.invoice_number}."})
    reference = str(data.get("reference") or "").strip()
    with transaction.atomic():
        invoice.paid_amount = paid - amount
        total = Decimal(str(invoice.total_amount or 0))
        invoice.payment_status = "PAID" if total > 0 and invoice.paid_amount >= total else (
            "PARTIAL" if invoice.paid_amount > 0 else "UNPAID")
        meta = dict(invoice.metadata or {})
        meta["advancePaid"] = float(invoice.paid_amount)
        meta["balanceDue"] = float(max(Decimal("0"), total - invoice.paid_amount))
        meta["chequeBounces"] = list(meta.get("chequeBounces") or []) + [{
            "date": date.today().isoformat(), "amount": float(amount), "reference": reference,
            "note": str(data.get("note") or "").strip(),
        }]
        invoice.metadata = meta
        invoice.save(update_fields=["paid_amount", "payment_status", "metadata", "updated_at"])
        posting.post_receipt(invoice, -amount, mode=str(data.get("paymentMode") or "Cheque"),
                             note=f"Cheque {reference} bounced".replace("  ", " "))
    return {"invoiceNumber": invoice.invoice_number, "bounced": float(amount),
            "due": float(amount_due(invoice)), "paymentStatus": invoice.payment_status}
