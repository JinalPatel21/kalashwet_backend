from datetime import date
from decimal import Decimal
from django.db import transaction
from django.utils import timezone

from accounting.models import PartnerConfig, PartnerTransaction
from accounting.serializers import PartnerTransactionSerializer
from core.base import make_code
from core.services.partners_helper import DEFAULT_PARTNER_CONFIG
from karigar.models import PartyLedgerEntry
from karigar.models import UpadEntry


def n(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def get_partner_config_dict():
    config = {k: dict(v) for k, v in DEFAULT_PARTNER_CONFIG.items()}
    for row in PartnerConfig.objects.all():
        config[row.partner_key] = {
            **(row.extra or {}),
            "id": row.partner_id,
            "name": row.name,
            "phone": row.phone,
        }
    return config


def _partner_name_map(config=None):
    cfg = config or get_partner_config_dict()
    return {
        val.get("id", key): val.get("name", key)
        for key, val in cfg.items()
        if isinstance(val, dict)
    }


def record_partner_cashflow(partner_id, tx_type, amount, tx_date, description, extra=None):
    """Create a PartnerTransaction when money comes INTO or is WITHDRAWN FROM a partner account."""
    raw_pid = str(partner_id or "").strip()
    amt = Decimal(str(amount or 0))
    if not raw_pid or amt <= 0:
        return None
    from orders.utils import _resolve_partner_name
    pid, pname = _resolve_partner_name(raw_pid)
    if not pid:
        return None
    return PartnerTransaction.objects.create(
        partner_id=pid,
        partner_name=pname,
        tx_type=tx_type,
        amount=amt,
        tx_date=str(tx_date or date.today().isoformat())[:10],
        status="HELD",
        description=str(description or "")[:300],
        extra=dict(extra or {}),
    )


@transaction.atomic
def save_partner_config(config):
    for key, val in config.items():
        if key not in ("partner1", "partner2") or not isinstance(val, dict):
            continue
        known = {"id", "name", "phone"}
        extra = {k: v for k, v in val.items() if k not in known}
        partner_id = val.get("id") or ("p1" if key == "partner1" else "p2")
        name = str(val.get("name") or key)
        PartnerConfig.objects.update_or_create(
            partner_key=key,
            defaults={
                "partner_id": partner_id,
                "name": name,
                "phone": str(val.get("phone") or ""),
                "extra": extra,
            },
        )
        PartnerTransaction.objects.active().filter(partner_id=partner_id).update(partner_name=name)
    return get_partner_config_dict()


def partner_summary(config, rows):
    summary = {}
    for key, partner in config.items():
        partner_id = partner.get("id", key)
        collected = transferred = held = expenses = upad = 0.0
        for tx in rows:
            if tx.get("partnerId") != partner_id:
                continue
            amount = n(tx.get("amount"))
            kind = tx.get("type")
            if kind == "PERSONAL_COLLECTION":
                collected += amount
                if tx.get("status") == "HELD":
                    held += amount
                elif tx.get("status") == "TRANSFERRED":
                    transferred += amount
            elif kind == "POCKET_EXPENSE":
                expenses += amount
            elif kind == "COMPANY_UPAD":
                upad += amount
            elif kind == "TRANSFER_TO_COMPANY":
                transferred += amount
                held = max(0.0, held - amount)
        net = held - expenses
        summary[key] = {
            **partner,
            "totalCollected": collected,
            "heldInPersonalAccount": held,
            "transferredToCompany": transferred,
            "pocketExpensesPaid": expenses,
            "companyUpadTaken": upad,
            "netPosition": net,
            "statusLabel": "Owes to Company" if net > 0 else "Company Owes Partner" if net < 0 else "Settled",
        }
    return summary


def partner_dashboard(up_to=None):
    """Partner balances; with up_to ('YYYY-MM-DD') only entries up to that day count."""
    config = get_partner_config_dict()
    name_map = _partner_name_map(config)
    qs = PartnerTransaction.objects.active()
    if up_to:
        qs = qs.filter(tx_date__lte=str(up_to)[:10])
    rows = PartnerTransactionSerializer(qs, many=True).data
    for row in rows:
        if not row.get("partnerName"):
            row["partnerName"] = name_map.get(row.get("partnerId"), row.get("partnerId") or "Partner")
    summary = partner_summary(config, rows)
    return {
        "config": config,
        "summary": summary,
        "totalFundsHeldOutside": sum(row["heldInPersonalAccount"] for row in summary.values()),
        "totalPocketExpensesPending": sum(row["pocketExpensesPaid"] for row in summary.values()),
        "transactions": rows,
    }


@transaction.atomic
def create_partner_transaction(data):
    from karigar.services.upad import sync_upad_ledger

    payload = dict(data)
    if not payload.get("partnerName"):
        pid = payload.get("partnerId") or "p1"
        payload["partnerName"] = _partner_name_map().get(pid, "Partner")
    serializer = PartnerTransactionSerializer(data=payload)
    serializer.is_valid(raise_exception=True)
    tx = serializer.save()
    if tx.tx_type == "COMPANY_UPAD":
        mode = str((tx.extra or {}).get("paymentMode") or payload.get("paymentMode") or "Cash").strip() or "Cash"
        upad = UpadEntry.objects.create(
            voucher_no=make_code("UPD"),
            entry_date=tx.tx_date,
            person_name=tx.partner_name or "Partner",
            person_type="PARTNER",
            upad_type="PARTNER_DRAWINGS",
            amount=tx.amount,
            payment_mode=mode,
            purpose=tx.description or "Partner Upad",
            partner_transaction_id=str(tx.pk),
        )
        sync_upad_ledger(upad)
    return PartnerTransactionSerializer(tx).data


@transaction.atomic
def sync_updated_partner_transaction(tx):
    from karigar.services.upad import sync_upad_ledger

    mode = str((tx.extra or {}).get("paymentMode") or "Cash").strip() or "Cash"
    if tx.tx_type == "COMPANY_UPAD":
        for upad in UpadEntry.objects.active().filter(partner_transaction_id=str(tx.pk)):
            upad.entry_date = tx.tx_date
            upad.person_name = tx.partner_name or upad.person_name
            upad.amount = tx.amount
            upad.payment_mode = mode
            upad.purpose = tx.description or upad.purpose
            upad.save(update_fields=["entry_date", "person_name", "amount", "payment_mode", "purpose", "updated_at"])
            sync_upad_ledger(upad)
    elif tx.status == "TRANSFERRED":
        PartyLedgerEntry.objects.active().filter(
            extra__partnerTransactionId=str(tx.pk),
            category="PARTNER_COLLECTION_TRANSFER",
        ).update(
            party_name=tx.partner_name or "Partner",
            amount=tx.amount,
            payment_mode=mode,
        )


@transaction.atomic
def delete_partner_transaction(pk):
    from karigar.services.upad import remove_upad_ledger

    tx = PartnerTransaction.objects.active().select_for_update().filter(pk=int(pk)).first() if str(pk).isdigit() else None
    if not tx:
        return False
    tx.is_active = False
    tx.save(update_fields=["is_active", "updated_at"])
    for upad in UpadEntry.objects.active().filter(partner_transaction_id=str(tx.pk)):
        upad.is_active = False
        upad.save(update_fields=["is_active", "updated_at"])
        remove_upad_ledger(upad)
    PartyLedgerEntry.objects.active().filter(
        extra__partnerTransactionId=str(tx.pk),
        category="PARTNER_COLLECTION_TRANSFER",
    ).update(is_active=False)
    return True


@transaction.atomic
def transfer_to_company(transaction_id, reference=None, payment_mode=None, transfer_date=None):
    if not str(transaction_id).isdigit():
        return None
    tx = PartnerTransaction.objects.active().select_for_update().filter(pk=int(transaction_id)).first()
    if not tx or tx.status == "TRANSFERRED":
        return None
    mode = str(payment_mode or (tx.extra or {}).get("paymentMode") or "Bank Transfer").strip() or "Bank Transfer"
    entry_date = str(transfer_date or date.today().isoformat())[:10]
    tx.status = "TRANSFERRED"
    tx.transferred_at = timezone.now()
    tx.transfer_reference = str(reference or "")
    tx.save(update_fields=["status", "transferred_at", "transfer_reference", "updated_at"])

    PartyLedgerEntry.objects.create(
        voucher_no=make_code("PTR"),
        entry_date=entry_date,
        party_type="PARTNER",
        party_name=tx.partner_name or "Partner",
        category="PARTNER_COLLECTION_TRANSFER",
        transaction_type="CREDIT",
        amount=tx.amount,
        payment_mode=mode,
        description="Partner collection transferred to company",
        extra={"partnerTransactionId": str(tx.pk)},
    )
    return PartnerTransactionSerializer(tx).data
