from rest_framework import serializers

from core.base import make_code, now_iso
from operations.models import (
    ApprovalMemo,
    BankStatementLine,
    Branch,
    EInvoiceRecord,
    EWayBillRecord,
    HallmarkingJob,
    JournalEntry,
    LedgerAccount,
    PurchaseOrder,
    PurchaseReceipt,
    RepairJob,
    SalesReturn,
    StockTransfer,
    Supplier,
    SupplierPayment,
)


def _float(val, default=0.0):
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def _int(val, default=0):
    try:
        return int(float(val)) if val is not None else default
    except (TypeError, ValueError):
        return default


class BranchSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    branchType = serializers.CharField(source="branch_type", required=False, default="SHOWROOM")
    managerName = serializers.CharField(source="manager_name", required=False, allow_blank=True, default="")

    class Meta:
        model = Branch
        fields = [
            "id", "code", "name", "branchType", "phone", "address",
            "city", "gstin", "managerName", "status", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class SupplierSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    supplierType = serializers.CharField(source="supplier_type", required=False, default="GOLD_BULLION")
    balanceDue = serializers.FloatField(source="balance_due", required=False, default=0)

    class Meta:
        model = Supplier
        fields = [
            "id", "name", "supplierType", "phone", "email", "address",
            "gstin", "balanceDue", "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class PurchaseOrderSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    poNumber = serializers.CharField(source="po_number", required=False)
    supplierId = serializers.SerializerMethodField()
    supplierName = serializers.CharField(source="supplier_name", required=False, allow_blank=True, default="")
    orderDate = serializers.CharField(source="order_date", required=False, allow_blank=True, default="")
    expectedDate = serializers.CharField(source="expected_date", required=False, allow_blank=True, default="")
    totalAmount = serializers.FloatField(source="total_amount", required=False, default=0)

    class Meta:
        model = PurchaseOrder
        fields = [
            "id", "poNumber", "supplierId", "supplierName", "category",
            "orderDate", "expectedDate", "totalAmount", "status", "items", "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def get_supplierId(self, obj):
        return str(obj.supplier_id) if obj.supplier_id else ""


class PurchaseReceiptSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    receiptNumber = serializers.CharField(source="receipt_number", required=False)
    purchaseOrderId = serializers.SerializerMethodField()
    supplierId = serializers.SerializerMethodField()
    supplierName = serializers.CharField(source="supplier_name", required=False, allow_blank=True, default="")
    receiptDate = serializers.CharField(source="receipt_date", required=False, allow_blank=True, default="")
    totalAmount = serializers.FloatField(source="total_amount", required=False, default=0)
    paidAmount = serializers.FloatField(source="paid_amount", required=False, default=0)
    paymentMode = serializers.CharField(source="payment_mode", required=False, allow_blank=True, default="Bank Transfer")

    class Meta:
        model = PurchaseReceipt
        fields = [
            "id", "receiptNumber", "purchaseOrderId", "supplierId", "supplierName",
            "category", "receiptDate", "totalAmount", "paidAmount", "paymentMode",
            "items", "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def get_purchaseOrderId(self, obj):
        return str(obj.purchase_order_id) if obj.purchase_order_id else ""

    def get_supplierId(self, obj):
        return str(obj.supplier_id) if obj.supplier_id else ""


class SupplierPaymentSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    voucherNo = serializers.CharField(source="voucher_no")
    supplierId = serializers.SerializerMethodField()
    supplierName = serializers.CharField(source="supplier_name")
    amount = serializers.FloatField()
    paymentDate = serializers.CharField(source="payment_date")
    paymentMode = serializers.CharField(source="payment_mode")
    referenceNumber = serializers.CharField(source="reference_number")

    class Meta:
        model = SupplierPayment
        fields = [
            "id", "voucherNo", "supplierId", "supplierName", "amount",
            "paymentDate", "paymentMode", "referenceNumber", "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def get_supplierId(self, obj):
        return str(obj.supplier_id)


class SalesReturnSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    returnNumber = serializers.CharField(source="return_number", required=False)
    invoiceId = serializers.SerializerMethodField()
    invoiceNumber = serializers.CharField(source="invoice_number", required=False, allow_blank=True, default="")
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True, default="")
    returnDate = serializers.CharField(source="return_date", required=False, allow_blank=True, default="")
    refundAmount = serializers.FloatField(source="refund_amount", required=False, default=0)
    qcStatus = serializers.CharField(source="qc_status", required=False, default="PENDING_QC")
    restockCategory = serializers.CharField(source="restock_category", required=False, default="jewellery")
    restockItemId = serializers.CharField(source="restock_item_id", required=False, allow_blank=True, default="")

    class Meta:
        model = SalesReturn
        fields = [
            "id", "returnNumber", "invoiceId", "invoiceNumber", "customerName",
            "returnDate", "refundAmount", "qcStatus", "restockCategory",
            "restockItemId", "restocked", "reason", "items", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def get_invoiceId(self, obj):
        return str(obj.invoice_id) if obj.invoice_id else ""


class RepairJobSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    repairNumber = serializers.CharField(source="repair_number", required=False)
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True, default="")
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True, default="")
    itemDescription = serializers.CharField(source="item_description", required=False, allow_blank=True, default="")
    receivedWeightGrams = serializers.FloatField(source="received_weight_grams", required=False, default=0)
    estimatedCost = serializers.FloatField(source="estimated_cost", required=False, default=0)
    receivedDate = serializers.CharField(source="received_date", required=False, allow_blank=True, default="")
    dueDate = serializers.CharField(source="due_date", required=False, allow_blank=True, default="")

    class Meta:
        model = RepairJob
        fields = [
            "id", "repairNumber", "customerName", "customerPhone", "itemDescription",
            "receivedWeightGrams", "estimatedCost", "status", "receivedDate",
            "dueDate", "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class StockTransferSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    transferNumber = serializers.CharField(source="transfer_number", required=False)
    fromBranch = serializers.CharField(source="from_branch", required=False, allow_blank=True, default="")
    toBranch = serializers.CharField(source="to_branch", required=False, allow_blank=True, default="")
    itemId = serializers.CharField(source="item_id", required=False, allow_blank=True, default="")
    itemLabel = serializers.CharField(source="item_label", required=False, allow_blank=True, default="")
    transferDate = serializers.CharField(source="transfer_date", required=False, allow_blank=True, default="")
    receivedAt = serializers.CharField(source="received_at", required=False, allow_blank=True, default="")

    class Meta:
        model = StockTransfer
        fields = [
            "id", "transferNumber", "fromBranch", "toBranch", "category",
            "itemId", "itemLabel", "status", "transferDate", "receivedAt",
            "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class ApprovalMemoSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    memoNumber = serializers.CharField(source="memo_number", required=False)
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True, default="")
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True, default="")
    itemId = serializers.CharField(source="item_id", required=False, allow_blank=True, default="")
    itemLabel = serializers.CharField(source="item_label", required=False, allow_blank=True, default="")
    issueDate = serializers.CharField(source="issue_date", required=False, allow_blank=True, default="")
    dueDate = serializers.CharField(source="due_date", required=False, allow_blank=True, default="")
    closedAt = serializers.CharField(source="closed_at", required=False, allow_blank=True, default="")

    class Meta:
        model = ApprovalMemo
        fields = [
            "id", "memoNumber", "customerName", "customerPhone", "category",
            "itemId", "itemLabel", "issueDate", "dueDate", "status", "closedAt",
            "items", "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class HallmarkingJobSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    jobNumber = serializers.CharField(source="job_number", required=False)
    centerName = serializers.CharField(source="center_name", required=False, allow_blank=True, default="BIS Hallmarking Centre")
    itemId = serializers.CharField(source="item_id", required=False, allow_blank=True, default="")
    itemLabel = serializers.CharField(source="item_label", required=False, allow_blank=True, default="")
    hallmarkNumber = serializers.CharField(source="hallmark_number", required=False, allow_blank=True, default="")
    sentDate = serializers.CharField(source="sent_date", required=False, allow_blank=True, default="")

    class Meta:
        model = HallmarkingJob
        fields = [
            "id", "jobNumber", "centerName", "category", "itemId", "itemLabel",
            "huid", "hallmarkNumber", "status", "sentDate", "notes", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class EInvoiceRecordSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    invoiceId = serializers.SerializerMethodField()
    invoiceNumber = serializers.CharField(source="invoice_number", required=False, allow_blank=True, default="")
    ackNo = serializers.CharField(source="ack_no", required=False, allow_blank=True, default="")
    ackDate = serializers.CharField(source="ack_date", required=False, allow_blank=True, default="")

    class Meta:
        model = EInvoiceRecord
        fields = ["id", "invoiceId", "invoiceNumber", "irn", "ackNo", "ackDate", "status", "payload", "created_at"]

    def get_id(self, obj):
        return str(obj.pk)

    def get_invoiceId(self, obj):
        return str(obj.invoice_id) if obj.invoice_id else ""


class EWayBillRecordSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    ewbNumber = serializers.CharField(source="ewb_number", required=False)
    invoiceNumber = serializers.CharField(source="invoice_number", required=False, allow_blank=True, default="")
    transporterName = serializers.CharField(source="transporter_name", required=False, allow_blank=True, default="")
    vehicleNumber = serializers.CharField(source="vehicle_number", required=False, allow_blank=True, default="")
    fromPlace = serializers.CharField(source="from_place", required=False, allow_blank=True, default="")
    toPlace = serializers.CharField(source="to_place", required=False, allow_blank=True, default="")
    distanceKm = serializers.IntegerField(source="distance_km", required=False, default=0)
    validUpto = serializers.CharField(source="valid_upto", required=False, allow_blank=True, default="")

    class Meta:
        model = EWayBillRecord
        fields = [
            "id", "ewbNumber", "invoiceNumber", "transporterName", "vehicleNumber",
            "fromPlace", "toPlace", "distanceKm", "status", "validUpto", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class LedgerAccountSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    accountType = serializers.CharField(source="account_type", required=False, default="ASSET")
    openingBalance = serializers.FloatField(source="opening_balance", required=False, default=0)
    isSystem = serializers.BooleanField(source="is_system", required=False, default=False)

    class Meta:
        model = LedgerAccount
        fields = ["id", "code", "name", "accountType", "openingBalance", "isSystem", "extra", "created_at"]

    def get_id(self, obj):
        return str(obj.pk)


class JournalEntrySerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    entryNumber = serializers.CharField(source="entry_number", required=False)
    entryDate = serializers.CharField(source="entry_date", required=False, allow_blank=True, default="")
    sourceKind = serializers.CharField(source="source_kind", required=False, allow_blank=True, default="")
    sourceId = serializers.CharField(source="source_id", required=False, allow_blank=True, default="")
    totalDebit = serializers.FloatField(source="total_debit", required=False, default=0)
    totalCredit = serializers.FloatField(source="total_credit", required=False, default=0)

    class Meta:
        model = JournalEntry
        fields = [
            "id", "entryNumber", "entryDate", "narration", "sourceKind",
            "sourceId", "lines", "totalDebit", "totalCredit", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)


class BankStatementLineSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    statementDate = serializers.CharField(source="statement_date", required=False, allow_blank=True, default="")
    bankAccount = serializers.CharField(source="bank_account", required=False, default="Primary Current Account")
    debit = serializers.FloatField(required=False, default=0)
    credit = serializers.FloatField(required=False, default=0)
    matchedSourceKind = serializers.CharField(source="matched_source_kind", required=False, allow_blank=True, default="")
    matchedSourceId = serializers.CharField(source="matched_source_id", required=False, allow_blank=True, default="")

    class Meta:
        model = BankStatementLine
        fields = [
            "id", "statementDate", "bankAccount", "reference", "description",
            "debit", "credit", "matched", "matchedSourceKind", "matchedSourceId", "extra", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)
