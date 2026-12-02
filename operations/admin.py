from django.contrib import admin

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

for _model in [
    Branch,
    Supplier,
    PurchaseOrder,
    PurchaseReceipt,
    SupplierPayment,
    SalesReturn,
    RepairJob,
    StockTransfer,
    ApprovalMemo,
    HallmarkingJob,
    EInvoiceRecord,
    EWayBillRecord,
    LedgerAccount,
    JournalEntry,
    BankStatementLine,
    PostedFinanceSource,
]:
    admin.site.register(_model)
