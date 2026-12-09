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
    from accounting.services.rozmel import build_rozmel_summary
    from reports.services.ca import balance_sheet_report

    roz_closing = (build_rozmel_summary(all_dates=True).get("balances") or {}).get("closing") or {}
    bs_assets = (balance_sheet_report().get("assets") or {})
    cash_ok = abs(max(0.0, float(roz_closing.get("cash") or 0)) - float(bs_assets.get("cashInHand") or 0)) < 0.05
    bank_ok = abs(max(0.0, float(roz_closing.get("bank") or 0)) - float(bs_assets.get("bankBalances") or 0)) < 0.05
    parity_ok = cash_ok and bank_ok

    neg_stock = []
    for bar in BullionStock.objects.active().filter(weight_grams__lt=0):
        neg_stock.append(f"Bullion {bar.batch_number}: {bar.weight_grams}g")
    for lot in DiamondLot.objects.active().filter(available_carats__lt=0):
        neg_stock.append(f"Diamond {lot.lot_number}: {lot.available_carats}ct")
    for piece in JewelleryStock.objects.active().filter(net_weight_grams__lt=0):
        neg_stock.append(f"Jewellery {piece.sku}: {piece.net_weight_grams}g")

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
        {
            "id": "rozmel_bs_parity",
            "key": "rozmel_bs_parity",
            "title": "Cashbook & Balance Sheet Parity",
            "label": "Daily Rozmel cash/bank equals Balance Sheet",
            "score": "100% PASS" if parity_ok else "WARN",
            "status": "PASS" if parity_ok else "WARN",
            "details": "Closing Drawer Cash and Bank Balances reconcile cleanly with the Balance Sheet." if parity_ok else "Closing Rozmel balances diverge from Balance Sheet figures.",
            "detail": "Rozmel matches Balance Sheet" if parity_ok else "Parity mismatch",
            "discrepancies": [],
        },
        {
            "id": "stock_anomaly_check",
            "key": "stock_anomaly_check",
            "title": "Vault Negative Stock Guard",
            "label": "Zero negative bullion, diamond, or jewellery balances",
            "score": "100% PASS" if not neg_stock else "WARN",
            "status": "PASS" if not neg_stock else "WARN",
            "details": "All active vault stock balances are non-negative." if not neg_stock else f"{len(neg_stock)} negative stock balance(s) detected.",
            "detail": f"{len(neg_stock)} negative stock anomalies",
            "discrepancies": neg_stock,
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

    from core.backup_scheduler import backup_status, run_backup

    data = dict(payload or {})
    frequency = str(data.get("frequency") or "DAILY").upper()
    if frequency not in ("DAILY", "WEEKLY"):
        raise ValueError("Frequency must be DAILY or WEEKLY.")
    enabled = bool(data.get("enabled", True))
    try:
        hour = int(data.get("hour", 23))
        minute = int(data.get("minute", 0))
        weekday = int(data.get("weekday", 6))
        keep_last = int(data.get("keepLast", 30))
    except (TypeError, ValueError):
        raise ValueError("Time, day and 'keep last' must be numbers.")
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= weekday <= 6):
        raise ValueError("Please choose a valid time and day.")
    if not 1 <= keep_last <= 365:
        raise ValueError("Keep between 1 and 365 backups.")
    copy_to = str(data.get("copyToFolder") or "").strip()
    if copy_to and not Path(copy_to).is_absolute():
        raise ValueError("The copy folder must be a full path, like D:\\ERP-Backups.")

    # Servers that run Celery beat (cloud) also get the cron entry; the desktop
    # app uses the built-in timer (core.backup_scheduler). Both share lastRunAt,
    # so a backup is never taken twice for the same slot.
    try:
        from django_celery_beat.models import CrontabSchedule, PeriodicTask
        cron_day = "*" if frequency == "DAILY" else str((weekday + 1) % 7)  # cron: 0 = Sunday
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute=str(minute), hour=str(hour), day_of_week=cron_day, day_of_month="*", month_of_year="*"
        )
        PeriodicTask.objects.update_or_create(
            name="kalashwet-erp-auto-backup",
            defaults={"crontab": schedule, "task": "core.tasks.run_scheduled_erp_backup", "enabled": enabled},
        )
    except Exception:
        pass

    # Keep the run history (lastRunAt, lastFile...) and change only the plan.
    record = get_settings_record()
    cfg = dict(record.data or {})
    cfg["backupSchedule"] = {
        **dict(cfg.get("backupSchedule") or {}),
        "enabled": enabled, "frequency": frequency, "hour": hour, "minute": minute,
        "weekday": weekday, "keepLast": keep_last, "copyToFolder": copy_to, "updatedAt": now_iso(),
    }
    record.data = cfg
    record.save(update_fields=["data", "updated_at"])

    if data.get("runNow"):
        run_backup(reason="manual")
    return backup_status()
