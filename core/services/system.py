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
from orders.models import JobCard, ManufacturingOrder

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
    ("stockMovements", StockMovement),
    ("inventoryCountSessions", InventoryCountSession),
    ("parties", PartyAccount),
    ("ledgers", PartyLedgerEntry),
    ("upad", UpadEntry),
    ("orders", ManufacturingOrder),
    ("jobCards", JobCard),
    ("invoices", TaxInvoice),
    ("quotations", Quotation),
    ("expenses", Expense),
    ("loans", BusinessLoan),
    ("oldGold", OldGoldVoucher),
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
    ("ledgerAccounts", LedgerAccount),
    ("journals", JournalEntry),
    ("bankLines", BankStatementLine),
    ("postedFinanceSources", PostedFinanceSource),
]

TRANSACTIONAL_RESET_MODELS = [
    PostedFinanceSource,
    BankStatementLine,
    JournalEntry,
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
    TaxInvoice,
    Quotation,
    JobCard,
    ManufacturingOrder,
    StockMovement,
    InventoryCountSession,
    PartyLedgerEntry,
    UpadEntry,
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


def audit_summary():
    counts = _model_counts()
    invoices = list(TaxInvoice.objects.active())
    orders = list(ManufacturingOrder.objects.active())
    journals = list(JournalEntry.objects.active())

    unbalanced_journals = [
        j.entry_number
        for j in journals
        if round(float(j.total_debit), 2) != round(float(j.total_credit), 2)
    ]
    unpaid_invoices = sum(1 for inv in invoices if inv.payment_status != "PAID")
    orphan_job_cards = JobCard.objects.active().filter(order__isnull=True).count()

    checks = [
        {
            "key": "journal_balance",
            "label": "Double-entry journal debit/credit balance",
            "status": "PASS" if not unbalanced_journals else "WARN",
            "detail": "All journal entries balanced" if not unbalanced_journals else f"{len(unbalanced_journals)} unbalanced",
        },
        {
            "key": "job_card_linkage",
            "label": "Job card to order linkage",
            "status": "PASS" if orphan_job_cards == 0 else "WARN",
            "detail": f"{orphan_job_cards} unlinked active job card(s)",
        },
        {
            "key": "rates_configured",
            "label": "Live metal rates configured",
            "status": "PASS" if float(get_rates_dict().get("gold24k") or 0) > 0 else "WARN",
            "detail": f"24K rate: {get_rates_dict().get('gold24k', 0)}",
        },
    ]

    summary_stats = {
        "totalOrderValue": round(sum(float(o.total_amount) for o in orders), 2),
        "totalInvoiceValue": round(sum(float(i.total_amount) for i in invoices), 2),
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


def _serialize_snapshot_data():
    return {
        key: django_serializers.serialize("python", model.objects.all())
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
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise ValueError("Invalid backup payload: missing 'data' mapping.")

    # Save pre-restore safety snapshot before modifying rows
    SystemBackupSnapshot.objects.create(
        kind="pre_restore",
        format_version="kalashwet-erp-postgres-v2",
        snapshot={"exportedAt": now_iso(), "data": _serialize_snapshot_data()},
    )

    data = payload["data"]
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
    return {
        "resetAt": now_iso(),
        "deleted": deleted_counts,
    }
