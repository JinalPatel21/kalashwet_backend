import json
from pathlib import Path

from django.conf import settings as django_settings
from django.core import serializers as django_serializers
from django.db import transaction

from accounting.models import (
    BusinessLoan,
    Expense,
    OldGoldVoucher,
    PartnerConfig,
    PartnerTransaction,
)
from billing.models import Quotation, TaxInvoice
from core.base import now_iso
from core.models import (
    ERPRole,
    ERPRoleAssignment,
    ERPSettings,
    LiveMetalRate,
    SystemBackupSnapshot,
)
from core.services.rates import get_rates_dict
from designs.models import CustomDesignRequest, Design
from inventory.models import (
    BullionStock,
    DiamondLot,
    InventoryCountSession,
    JewelleryStock,
    StockMovement,
)
from karigar.models import PartyAccount, PartyLedgerEntry, UpadEntry
from operations.models import (
    ApprovalMemo,
    BankStatementLine,
    Branch,
    EInvoiceRecord,
    EWayBillRecord,
    HallmarkingJob,
    JournalEntry,
    LedgerAccount,
    PostedFinanceSource,
    PurchaseOrder,
    PurchaseReceipt,
    RepairJob,
    SalesReturn,
    StockTransfer,
    Supplier,
    SupplierPayment,
)
from orders.models import CastingTree, JobCard, ManufacturingOrder, WorkshopRecoveryEntry
from crm.models import (
    CustomerProfile, CustomerRateBooking, LoyaltyTransaction, NotificationLog, NotificationTemplate,
    SalesStaff, SavingSchemePlan, SchemeEnrollment, SchemeInstallment, StaffAttendance, StaffPayrollRun,
)
from inventory.models import DiamondCertificate, StoneAssortmentLog
from accounting.models import RefiningBatch
from operations.models import ExhibitionEvent, InsurancePolicy, TDSEntry

BACKUP_MODELS = [
    ("roles", ERPRole),
    ("roleAssignments", ERPRoleAssignment),
    ("settings", ERPSettings),
    ("rates", LiveMetalRate),
    ("designs", Design),
    ("customRequests", CustomDesignRequest),
    ("jewelleryStock", JewelleryStock),
    ("bullionStock", BullionStock),
    ("diamondLots", DiamondLot),
    ("diamondCertificates", DiamondCertificate),
    ("stoneAssortments", StoneAssortmentLog),
    ("stockMovements", StockMovement),
    ("inventoryCountSessions", InventoryCountSession),
    ("parties", PartyAccount),
    ("ledgers", PartyLedgerEntry),
    ("upad", UpadEntry),
    ("orders", ManufacturingOrder),
    ("jobCards", JobCard),
    ("castingTrees", CastingTree),
    ("workshopRecovery", WorkshopRecoveryEntry),
    ("invoices", TaxInvoice),
    ("quotations", Quotation),
    ("expenses", Expense),
    ("loans", BusinessLoan),
    ("oldGold", OldGoldVoucher),
    ("refiningBatches", RefiningBatch),
    ("partnerConfigs", PartnerConfig),
    ("partnerTransactions", PartnerTransaction),
    ("branches", Branch),
    ("suppliers", Supplier),
    ("purchaseOrders", PurchaseOrder),
    ("purchases", PurchaseReceipt),
    ("supplierPayments", SupplierPayment),
    ("returns", SalesReturn),
    ("repairs", RepairJob),
    ("transfers", StockTransfer),
    ("approvalMemos", ApprovalMemo),
    ("hallmarkingJobs", HallmarkingJob),
    ("einvoices", EInvoiceRecord),
    ("ewaybillRecords", EWayBillRecord),
    ("insurancePolicies", InsurancePolicy),
    ("exhibitionEvents", ExhibitionEvent),
    ("tdsEntries", TDSEntry),
    ("ledgerAccounts", LedgerAccount),
    ("journals", JournalEntry),
    ("bankLines", BankStatementLine),
    ("postedFinanceSources", PostedFinanceSource),
    ("customers", CustomerProfile),
    ("loyaltyTransactions", LoyaltyTransaction),
    ("schemePlans", SavingSchemePlan),
    ("schemeEnrollments", SchemeEnrollment),
    ("schemeInstallments", SchemeInstallment),
    ("rateBookings", CustomerRateBooking),
    ("salesStaff", SalesStaff),
    ("staffAttendance", StaffAttendance),
    ("staffPayrollRuns", StaffPayrollRun),
    ("notificationTemplates", NotificationTemplate),
    ("notificationLogs", NotificationLog),
]

TRANSACTIONAL_RESET_MODELS = [
    NotificationLog,
    LoyaltyTransaction,
    CustomerRateBooking,
    SchemeInstallment,
    SchemeEnrollment,
    CustomerProfile,
    StaffPayrollRun,
    StaffAttendance,
    PostedFinanceSource,
    BankStatementLine,
    JournalEntry,
    TDSEntry,
    ExhibitionEvent,
    InsurancePolicy,
    RefiningBatch,
    EInvoiceRecord,
    EWayBillRecord,
    HallmarkingJob,
    ApprovalMemo,
    StockTransfer,
    RepairJob,
    SalesReturn,
    SupplierPayment,
    PurchaseReceipt,
    PurchaseOrder,
    Supplier,
    TaxInvoice,
    Quotation,
    JobCard,
    WorkshopRecoveryEntry,
    CastingTree,
    ManufacturingOrder,
    CustomDesignRequest,
    StoneAssortmentLog,
    DiamondCertificate,
    DiamondLot,
    BullionStock,
    JewelleryStock,
    StockMovement,
    InventoryCountSession,
    PartyLedgerEntry,
    UpadEntry,
    PartyAccount,
    Expense,
    BusinessLoan,
    OldGoldVoucher,
    PartnerTransaction,
]


def _model_counts():
    return {
        "orders": ManufacturingOrder.objects.active().count(),
        "jobCards": JobCard.objects.active().count(),
        "invoices": TaxInvoice.objects.active().count(),
        "quotations": Quotation.objects.active().count(),
        "parties": PartyAccount.objects.active().count(),
        "ledgers": PartyLedgerEntry.objects.active().count(),
        "upad": UpadEntry.objects.active().count(),
        "designs": Design.objects.active().count(),
        "customRequests": CustomDesignRequest.objects.active().count(),
        "jewelleryStock": JewelleryStock.objects.active().count(),
        "bullionStock": BullionStock.objects.active().count(),
        "diamondLots": DiamondLot.objects.active().count(),
        "stockMovements": StockMovement.objects.count(),
        "expenses": Expense.objects.active().count(),
        "loans": BusinessLoan.objects.active().count(),
        "oldGold": OldGoldVoucher.objects.active().count(),
        "partnerTransactions": PartnerTransaction.objects.active().count(),
        "branches": Branch.objects.active().count(),
        "suppliers": Supplier.objects.active().count(),
        "purchases": PurchaseReceipt.objects.active().count(),
        "returns": SalesReturn.objects.active().count(),
        "repairs": RepairJob.objects.active().count(),
        "transfers": StockTransfer.objects.active().count(),
        "approvalMemos": ApprovalMemo.objects.active().count(),
        "hallmarkingJobs": HallmarkingJob.objects.active().count(),
        "journals": JournalEntry.objects.active().count(),
    }


def _unwrap_backup_data(payload):
    if not isinstance(payload, dict):
        return None
    node = payload.get("backupData") if isinstance(payload.get("backupData"), dict) else payload
    if isinstance(node.get("data"), dict) and isinstance(node["data"].get("data"), dict):
        node = node["data"]
    if isinstance(node.get("data"), dict):
        return node["data"]
    # Also accept direct model-key mapping if exported manually
    known_keys = {key for key, _ in BACKUP_MODELS}
    if any(k in node for k in known_keys):
        return node
    return None


def audit_summary():
    counts = _model_counts()
    invoices = list(TaxInvoice.objects.active())
    orders = list(ManufacturingOrder.objects.active())
    journals = list(JournalEntry.objects.active())
    parties = list(PartyAccount.objects.active())
    expenses = list(Expense.objects.active())

    unbalanced_journals = [
        j.entry_number
        for j in journals
        if round(float(j.total_debit), 2) != round(float(j.total_credit), 2)
    ]
    unpaid_invoices = sum(1 for inv in invoices if inv.payment_status != "PAID")
    orphan_job_cards = JobCard.objects.active().filter(order__isnull=True).count()
    rate_24k = float(get_rates_dict().get("gold24k") or 0)

    checks = [
        {
            "id": "journal_balance",
            "key": "journal_balance",
            "title": "Double-Entry Journal Integrity",
            "label": "Double-entry journal debit/credit balance",
            "score": "100% PASS" if not unbalanced_journals else "WARN",
            "status": "PASS" if not unbalanced_journals else "WARN",
            "details": "All posted double-entry vouchers match debit vs credit totals." if not unbalanced_journals else f"{len(unbalanced_journals)} unbalanced voucher(s) detected.",
            "detail": "All journal entries balanced" if not unbalanced_journals else f"{len(unbalanced_journals)} unbalanced",
            "discrepancies": unbalanced_journals,
        },
        {
            "id": "job_card_linkage",
            "key": "job_card_linkage",
            "title": "Manufacturing Order & Job Card Sync",
            "label": "Job card to order linkage",
            "score": "100% PASS" if orphan_job_cards == 0 else "WARN",
            "status": "PASS" if orphan_job_cards == 0 else "WARN",
            "details": "Every active workshop job card links cleanly to a parent order." if orphan_job_cards == 0 else f"{orphan_job_cards} unlinked active job card(s) found.",
            "detail": f"{orphan_job_cards} unlinked active job card(s)",
            "discrepancies": [],
        },
        {
            "id": "rates_configured",
            "key": "rates_configured",
            "title": "Live Bullion & Purity Rates",
            "label": "Live metal rates configured",
            "score": "100% PASS" if rate_24k > 0 else "WARN",
            "status": "PASS" if rate_24k > 0 else "WARN",
            "details": f"Active 24K reference rate configured at ₹{rate_24k:,.0f}/g." if rate_24k > 0 else "Configure live 24K metal rate in Live Metal Rates Setup.",
            "detail": f"24K rate: {rate_24k}",
            "discrepancies": [],
        },
    ]

    total_customers = sum(1 for p in parties if str(p.party_type or "").upper() == "CUSTOMER")
    total_karigars = sum(1 for p in parties if str(p.party_type or "").upper() != "CUSTOMER")
    total_invoice_value = round(sum(float(i.total_amount) for i in invoices), 2)
    total_order_value = round(sum(float(o.total_amount) for o in orders), 2)
    total_disbursements = round(sum(float(e.amount) for e in expenses), 2)

    summary_stats = {
        "totalOrders": counts["orders"],
        "totalCustomers": total_customers,
        "totalKarigars": total_karigars,
        "totalLedgers": counts["ledgers"],
        "totalStockPieces": counts["jewelleryStock"] + counts["bullionStock"] + counts["diamondLots"],
        "allTimeRevenue": total_invoice_value,
        "allTimeDisbursements": total_disbursements,
        "totalOrderValue": total_order_value,
        "totalInvoiceValue": total_invoice_value,
        "unpaidInvoiceCount": unpaid_invoices,
        "backupSnapshotsCount": SystemBackupSnapshot.objects.count(),
        "activeRolesCount": ERPRole.objects.count(),
    }

    return {
        "generatedAt": now_iso(),
        "counts": counts,
        "summaryStats": summary_stats,
        "checks": checks,
    }


def write_backup_file(snapshot):
    """Write a backup snapshot to the private BACKUP_ROOT directory.

    Never write backups under MEDIA_ROOT: media is served publicly, and a
    backup holds every customer, invoice and ledger row.
    """
    backup_dir = Path(django_settings.BACKUP_ROOT)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = snapshot["exportedAt"][:19].replace(":", "").replace("-", "")
    target = backup_dir / f"kalashwet-erp-auto-{stamp}.json"
    target.write_text(json.dumps(snapshot, default=str), encoding="utf-8")
    return target


def _serialize_snapshot_data():
    return {
        key: json.loads(django_serializers.serialize("json", model.objects.all()))
        for key, model in BACKUP_MODELS
    }


def export_backup_payload(kind="manual"):
    data = _serialize_snapshot_data()
    snapshot_payload = {
        "formatVersion": "kalashwet-erp-postgres-v2",
        "exportedAt": now_iso(),
        "counts": _model_counts(),
        "data": data,
    }
    SystemBackupSnapshot.objects.create(
        kind=kind,
        format_version=snapshot_payload["formatVersion"],
        snapshot=snapshot_payload,
    )
    return snapshot_payload


@transaction.atomic
def restore_backup_payload(payload):
    data = _unwrap_backup_data(payload)
    if data is None:
        raise ValueError("Invalid backup payload: missing 'data' mapping.")
    # Restore wipes every backed-up table first, so a partial payload would
    # silently erase whatever it leaves out. Require a complete backup.
    missing = [key for key, _ in BACKUP_MODELS if not isinstance(data.get(key), list)]
    if missing:
        raise ValueError(f"Incomplete backup payload; missing sections: {', '.join(missing)}.")

    # Save pre-restore safety snapshot before modifying rows
    SystemBackupSnapshot.objects.create(
        kind="pre_restore",
        format_version="kalashwet-erp-postgres-v2",
        snapshot={"exportedAt": now_iso(), "data": _serialize_snapshot_data()},
    )

    restored_counts = {}

    for _, model in reversed(BACKUP_MODELS):
        model.objects.all().delete()

    for key, model in BACKUP_MODELS:
        items = data.get(key) or []
        if items:
            for obj in django_serializers.deserialize("python", items):
                obj.save()
        restored_counts[key] = len(items)

    return {
        "restoredAt": now_iso(),
        "counts": restored_counts,
    }


@transaction.atomic
def reset_transactions_data():
    SystemBackupSnapshot.objects.create(
        kind="pre_reset",
        format_version="kalashwet-erp-postgres-v2",
        snapshot={"exportedAt": now_iso(), "data": _serialize_snapshot_data()},
    )
    deleted_counts = {}
    for model in TRANSACTIONAL_RESET_MODELS:
        deleted_count, _ = model.objects.all().delete()
        deleted_counts[model.__name__] = deleted_count
    custom_ledgers_deleted, _ = LedgerAccount.objects.filter(is_system=False).delete()
    deleted_counts["CustomLedgerAccount"] = custom_ledgers_deleted
    return {
        "resetAt": now_iso(),
        "deleted": deleted_counts,
    }


@transaction.atomic
def close_financial_year(payload):
    from reports.services.ca import balance_sheet_report
    from core.services.settings import get_settings_record

    data = dict(payload or {})
    closing_fy = str(data.get("closingFy") or "FY 2025-26").strip()
    next_fy = str(data.get("nextFy") or "FY 2026-27").strip()
    next_prefix = str(data.get("nextInvoicePrefix") or f"INV-{next_fy.replace(' ', '')[-5:]}").strip()

    snapshot = export_backup_payload(kind="fy_close")
    closing_bs = balance_sheet_report()

    record = get_settings_record()
    cfg = dict(record.data or {})
    history = list(cfg.get("financialYears") or [])
    entry = {
        "closingFy": closing_fy,
        "nextFy": next_fy,
        "closedAt": now_iso(),
        "nextInvoicePrefix": next_prefix,
        "closingAssets": closing_bs["assets"],
        "closingLiabilities": closing_bs["liabilitiesAndEquity"],
        "counts": snapshot["counts"],
    }
    history.insert(0, entry)
    cfg["financialYears"] = history[:20]
    tax = dict(cfg.get("tax") or {})
    tax["activeFinancialYear"] = next_fy
    tax["invoicePrefix"] = next_prefix
    cfg["tax"] = tax
    cfg["updatedAt"] = now_iso()
    record.data = cfg
    record.save(update_fields=["data", "updated_at"])
    return entry


def configure_backup_schedule(payload):
    from core.services.settings import get_settings_record

    data = dict(payload or {})
    frequency = str(data.get("frequency") or "DAILY").upper()
    enabled = bool(data.get("enabled", True))
    hour = int(data.get("hour", 23))
    minute = int(data.get("minute", 0))

    try:
        from django_celery_beat.models import CrontabSchedule, PeriodicTask
        cron_day = "*" if frequency == "DAILY" else "0"
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute=str(minute), hour=str(hour), day_of_week=cron_day, day_of_month="*", month_of_year="*"
        )
        PeriodicTask.objects.update_or_create(
            name="kalashwet-erp-auto-backup",
            defaults={"crontab": schedule, "task": "core.tasks.run_scheduled_erp_backup", "enabled": enabled},
        )
    except Exception:
        pass

    saved_file = ""
    if data.get("runNow"):
        saved_file = write_backup_file(export_backup_payload(kind="scheduled")).name

    record = get_settings_record()
    cfg = dict(record.data or {})
    cfg["backupSchedule"] = {"enabled": enabled, "frequency": frequency, "hour": hour, "minute": minute, "lastFile": saved_file, "updatedAt": now_iso()}
    record.data = cfg
    record.save(update_fields=["data", "updated_at"])
    return cfg["backupSchedule"]
