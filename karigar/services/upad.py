from datetime import date
from django.db import transaction
from django.utils import timezone

from karigar.models import PartyLedgerEntry, UpadEntry
from karigar.serializers import UpadEntrySerializer


def num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def filter_upad_queryset(queryset, *, upad_type=None, person_name=None, month=None):
    if upad_type and upad_type.upper() != "ALL":
        queryset = queryset.filter(upad_type=upad_type)
    if person_name:
        queryset = queryset.filter(person_name__icontains=person_name.strip())
    if month:
        queryset = queryset.filter(entry_date__startswith=month)
    return queryset


def summarize_upad_rows(rows, *, today=None):
    current_month = (today or date.today()).strftime("%Y-%m")
    partner_total = 0.0
    staff_total = 0.0
    month_total = 0.0
    people = {}

    for row in rows:
        amount = num(row.get("amount"))
        is_partner = row.get("upadType") == "PARTNER_DRAWINGS"
        if is_partner:
            partner_total += amount
        else:
            staff_total += amount
        if str(row.get("date") or "").startswith(current_month):
            month_total += amount

        person = row.get("personName") or "Unnamed"
        totals = people.setdefault(person, {"partner": 0.0, "staff": 0.0, "total": 0.0, "count": 0})
        totals["partner" if is_partner else "staff"] += amount
        totals["total"] += amount
        totals["count"] += 1

    return {
        "totalPartnerUpad": partner_total,
        "totalStaffAdvances": staff_total,
        "grandTotalUpad": partner_total + staff_total,
        "currentMonthUpad": month_total,
        "currentMonthStr": current_month,
        "personBreakdown": people,
    }


def sync_upad_ledger(upad_obj):
    party_type = "PARTNER" if upad_obj.upad_type == "PARTNER_DRAWINGS" else "STAFF"
    mode = upad_obj.payment_mode or "Cash"
    upad_extra = dict(upad_obj.extra or {})
    bank_acc = "" if "cash" in mode.lower() else str(upad_extra.get("bankAccount") or "").strip()
    PartyLedgerEntry.objects.update_or_create(
        voucher_no=upad_obj.voucher_no,
        defaults={
            "entry_date": upad_obj.entry_date,
            "party_name": upad_obj.person_name,
            "party_type": party_type,
            "category": "UPAD_DRAWINGS",
            "transaction_type": "DEBIT",
            "amount": upad_obj.amount,
            "payment_mode": mode,
            "description": f"{upad_obj.upad_type}: {upad_obj.person_name} [{upad_obj.purpose}]",
            "notes": upad_obj.notes or "",
            "extra": {"bankAccount": bank_acc} if bank_acc else {},
            "is_active": upad_obj.is_active,
        },
    )


def remove_upad_ledger(upad_obj):
    PartyLedgerEntry.objects.active().filter(voucher_no=upad_obj.voucher_no).update(is_active=False)


@transaction.atomic
def toggle_upad_settlement(record_id):
    obj = UpadEntry.objects.active().filter(pk=int(record_id)).first() if str(record_id).isdigit() else None
    if obj is None:
        return None
    obj.status = "ACTIVE" if obj.status == "SETTLED" else "SETTLED"
    obj.settled_at = timezone.now() if obj.status == "SETTLED" else None
    obj.save(update_fields=["status", "settled_at", "updated_at"])
    return UpadEntrySerializer(obj).data
