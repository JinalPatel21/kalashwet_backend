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


def _sync_upad_partner(upad_obj):
    from accounting.models import PartnerTransaction
    from orders.utils import _resolve_partner_name

    upad_extra = dict(upad_obj.extra or {})
    raw_pid = str(upad_extra.get("paidFromPartnerId") or upad_extra.get("partnerId") or "").strip() if upad_obj.is_active else ""
    existing = list(PartnerTransaction.objects.active().filter(extra__upadId=str(upad_obj.pk)))
    if not raw_pid or num(upad_obj.amount) <= 0:
        for ptx in existing:
            ptx.is_active = False
            ptx.save(update_fields=["is_active", "updated_at"])
        return
    pid, pname = _resolve_partner_name(raw_pid)
    if not pid:
        return
    for extra_ptx in existing[1:]:
        extra_ptx.is_active = False
        extra_ptx.save(update_fields=["is_active", "updated_at"])
    desc = f"Upad ({upad_obj.person_name}): {upad_obj.purpose or upad_obj.upad_type}"
    ptx_extra = {
        "upadId": str(upad_obj.pk),
        "voucherNo": upad_obj.voucher_no,
        "paymentMode": upad_obj.payment_mode or "Cash",
        "bankAccount": "" if "cash" in str(upad_obj.payment_mode or "").lower() else str(upad_extra.get("bankAccount") or ""),
    }
    if not existing:
        PartnerTransaction.objects.create(
            partner_id=pid,
            partner_name=pname,
            tx_type="POCKET_EXPENSE",
            amount=upad_obj.amount,
            tx_date=upad_obj.entry_date,
            status="HELD",
            description=desc[:300],
            extra=ptx_extra,
        )
    else:
        ptx = existing[0]
        ptx.partner_id = pid
        ptx.partner_name = pname
        ptx.amount = upad_obj.amount
        ptx.tx_date = upad_obj.entry_date
        ptx.description = desc[:300]
        ptx.extra = {**(ptx.extra or {}), **ptx_extra}
        ptx.save()


def sync_upad_ledger(upad_obj):
    party_type = "PARTNER" if upad_obj.upad_type == "PARTNER_DRAWINGS" else "STAFF"
    mode = upad_obj.payment_mode or "Cash"
    upad_extra = dict(upad_obj.extra or {})
    bank_acc = "" if "cash" in mode.lower() else str(upad_extra.get("bankAccount") or "").strip()
    pid = str(upad_extra.get("paidFromPartnerId") or upad_extra.get("partnerId") or "").strip()
    extra_meta = {}
    if bank_acc:
        extra_meta["bankAccount"] = bank_acc
    if pid:
        extra_meta["partnerId"] = pid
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
            "extra": extra_meta,
            "is_active": upad_obj.is_active,
        },
    )
    _sync_upad_partner(upad_obj)


def remove_upad_ledger(upad_obj):
    PartyLedgerEntry.objects.active().filter(voucher_no=upad_obj.voucher_no).update(is_active=False)
    from accounting.models import PartnerTransaction
    PartnerTransaction.objects.active().filter(extra__upadId=str(upad_obj.pk)).update(is_active=False)


@transaction.atomic
def toggle_upad_settlement(record_id):
    obj = UpadEntry.objects.active().filter(pk=int(record_id)).first() if str(record_id).isdigit() else None
    if obj is None:
        return None
    obj.status = "ACTIVE" if obj.status == "SETTLED" else "SETTLED"
    obj.settled_at = timezone.now() if obj.status == "SETTLED" else None
    obj.save(update_fields=["status", "settled_at", "updated_at"])
    return UpadEntrySerializer(obj).data
