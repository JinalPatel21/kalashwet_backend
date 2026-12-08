from rest_framework import serializers

from operations.models import (
    ApprovalMemo,
    BankStatementLine,
    Branch,
    EInvoiceRecord,
    EWayBillRecord,
    ExhibitionEvent,
    HallmarkingJob,
    InsurancePolicy,
    JournalEntry,
    LedgerAccount,
    PurchaseOrder,
    PurchaseReceipt,
    RepairJob,
    SalesReturn,
    StockTransfer,
    Supplier,
    SupplierPayment,
    TDSEntry,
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


class _OpsIdMixin(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()

    def get_id(self, obj):
        return str(obj.pk)


class BranchSerializer(_OpsIdMixin):
    branchType = serializers.CharField(source="branch_type", required=False, default="SHOWROOM")
    managerName = serializers.CharField(source="manager_name", required=False, allow_blank=True, default="")

    class Meta:
        model = Branch
        fields = [
            "id", "code", "name", "branchType", "phone", "address",
            "city", "gstin", "managerName", "status", "extra", "created_at",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["active"] = str(data.get("status") or "ACTIVE").upper() != "INACTIVE"
        return data


class SupplierSerializer(_OpsIdMixin):
    supplierType = serializers.CharField(source="supplier_type", required=False, default="GOLD_BULLION")
    balanceDue = serializers.FloatField(source="balance_due", required=False, default=0)

    class Meta:
        model = Supplier
        fields = [
            "id", "name", "supplierType", "phone", "email", "address",
            "gstin", "balanceDue", "notes", "extra", "created_at",
        ]


class PurchaseOrderSerializer(_OpsIdMixin):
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

    def get_supplierId(self, obj):
        return str(obj.supplier_id) if obj.supplier_id else ""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        raw_items = data.get("items") if isinstance(data.get("items"), list) else []
        lines = []
        for idx, line in enumerate(raw_items):
            if not isinstance(line, dict):
                continue
            lines.append({
                "id": str(line.get("id") or f"line-{instance.pk}-{idx + 1}"),
                "category": line.get("category") or str(data.get("category") or "jewellery").lower(),
                "identifier": line.get("identifier") or line.get("sku") or line.get("batchNumber") or line.get("description") or f"ITEM-{idx + 1}",
                "description": line.get("description") or line.get("title") or "Jewellery / Material Item",
                "unitRate": _float(line.get("unitRate") if line.get("unitRate") is not None else line.get("amount"), 0.0),
                "orderedQuantity": _int(line.get("orderedQuantity"), 1) or 1,
                "receivedQuantity": _int(line.get("receivedQuantity"), 1 if data.get("status") == "RECEIVED" else 0),
                **line,
            })
        data["lines"] = lines
        data["items"] = lines
        return data


class PurchaseReceiptSerializer(_OpsIdMixin):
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

    def get_purchaseOrderId(self, obj):
        return str(obj.purchase_order_id) if obj.purchase_order_id else ""

    def get_supplierId(self, obj):
        return str(obj.supplier_id) if obj.supplier_id else ""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        extra = data.get("extra") or {}
        data.setdefault("purchaseNumber", data.get("receiptNumber") or "")
        data.setdefault("date", data.get("receiptDate") or "")
        data.setdefault("total", _float(data.get("totalAmount"), 0.0))
        data.setdefault("supplierInvoiceNumber", extra.get("supplierInvoiceNumber") or data.get("receiptNumber") or "")
        data.setdefault("received", data.get("items") if isinstance(data.get("items"), list) else [])
        # Net of debit notes (goods sent back) and money the supplier paid back.
        from operations.purchase_returns import debit_note_total, purchase_due

        data["debitNoteTotal"] = float(debit_note_total(instance))
        data["dueAmount"] = float(purchase_due(instance))
        return data


class SupplierPaymentSerializer(_OpsIdMixin):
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

    def get_supplierId(self, obj):
        return str(obj.supplier_id)


class SalesReturnSerializer(_OpsIdMixin):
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

    def get_invoiceId(self, obj):
        return str(obj.invoice_id) if obj.invoice_id else ""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        extra = data.get("extra") or {}
        data.setdefault("amount", _float(data.get("refundAmount"), 0.0))
        data.setdefault("status", data.get("qcStatus") or "PENDING_QC")
        data.setdefault("itemDescription", extra.get("itemDescription") or "")
        data.setdefault("creditNoteNumber", extra.get("creditNoteNumber") or "")
        return data


class RepairJobSerializer(_OpsIdMixin):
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

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data.setdefault("ticketNumber", data.get("repairNumber") or "")
        data.setdefault("phone", data.get("customerPhone") or "")
        data.setdefault("estimate", _float(data.get("estimatedCost"), 0.0))
        return data


class StockTransferSerializer(_OpsIdMixin):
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

    def to_representation(self, instance):
        data = super().to_representation(instance)
        extra = data.get("extra") or {}
        data.setdefault("fromLocation", data.get("fromBranch") or "")
        data.setdefault("toLocation", data.get("toBranch") or "")
        data.setdefault("date", data.get("transferDate") or data.get("created_at") or "")
        data.setdefault("identifier", data.get("itemLabel") or data.get("itemId") or "")
        data.setdefault("description", extra.get("description") or "")
        return data


class ApprovalMemoSerializer(_OpsIdMixin):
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

    def to_representation(self, instance):
        data = super().to_representation(instance)
        extra = data.get("extra") or {}
        data.setdefault("recipientName", data.get("customerName") or "")
        data.setdefault("phone", data.get("customerPhone") or "")
        data.setdefault("identifier", data.get("itemLabel") or data.get("itemId") or "")
        data.setdefault("itemDescription", extra.get("itemDescription") or "")
        data.setdefault("recipientType", extra.get("recipientType") or "CUSTOMER")
        data.setdefault("expectedValue", _float(extra.get("expectedValue"), 0.0))
        data.setdefault("deposit", _float(extra.get("deposit"), 0.0))
        if str(data.get("status") or "").upper() == "OPEN":
            data["status"] = "OUT_ON_APPROVAL"
        return data


class HallmarkingJobSerializer(_OpsIdMixin):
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

    def to_representation(self, instance):
        data = super().to_representation(instance)
        extra = data.get("extra") or {}
        data.setdefault("centreName", data.get("centerName") or "")
        data.setdefault("identifier", data.get("itemLabel") or data.get("itemId") or "")
        data.setdefault("itemDescription", extra.get("itemDescription") or "")
        data.setdefault("challanNumber", extra.get("challanNumber") or data.get("jobNumber") or "")
        data.setdefault("expectedDate", extra.get("expectedDate") or "")
        data.setdefault("charges", extra.get("charges") if "charges" in extra else "")
        return data


class EInvoiceRecordSerializer(_OpsIdMixin):
    invoiceId = serializers.SerializerMethodField()
    invoiceNumber = serializers.CharField(source="invoice_number", required=False, allow_blank=True, default="")
    ackNo = serializers.CharField(source="ack_no", required=False, allow_blank=True, default="")
    ackDate = serializers.CharField(source="ack_date", required=False, allow_blank=True, default="")

    class Meta:
        model = EInvoiceRecord
        fields = ["id", "invoiceId", "invoiceNumber", "irn", "ackNo", "ackDate", "status", "payload", "created_at"]

    def get_invoiceId(self, obj):
        return str(obj.invoice_id) if obj.invoice_id else ""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data.setdefault("acknowledgementNumber", data.get("ackNo") or "")
        data.setdefault("acknowledgementDate", data.get("ackDate") or "")
        return data


class EWayBillRecordSerializer(_OpsIdMixin):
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

    def to_representation(self, instance):
        data = super().to_representation(instance)
        extra = data.get("extra") or {}
        data.setdefault("ewayBillNumber", data.get("ewbNumber") or "")
        data.setdefault("validUntil", data.get("validUpto") or data.get("created_at") or "")
        data.setdefault("customerName", extra.get("customerName") or "")
        data.setdefault("transportDocumentNumber", extra.get("transportDocumentNumber") or "")
        return data


class LedgerAccountSerializer(_OpsIdMixin):
    accountType = serializers.CharField(source="account_type", required=False, default="ASSET")
    openingBalance = serializers.FloatField(source="opening_balance", required=False, default=0)
    isSystem = serializers.BooleanField(source="is_system", required=False, default=False)

    class Meta:
        model = LedgerAccount
        fields = ["id", "code", "name", "accountType", "openingBalance", "isSystem", "extra", "created_at"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data.setdefault("type", data.get("accountType") or "ASSET")
        return data


class JournalEntrySerializer(_OpsIdMixin):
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


class BankStatementLineSerializer(_OpsIdMixin):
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

    def to_representation(self, instance):
        data = super().to_representation(instance)
        credit = _float(data.get("credit"), 0.0)
        debit = _float(data.get("debit"), 0.0)
        data.setdefault("date", data.get("statementDate") or "")
        data.setdefault("amount", credit if credit > 0 else -debit)
        data.setdefault("matchedLedgerId", data.get("matchedSourceId") or "")
        return data


class InsurancePolicySerializer(_OpsIdMixin):
    policyNumber = serializers.CharField(source="policy_number")
    policyType = serializers.CharField(source="policy_type", required=False, default="JEWELLERS_BLOCK")
    sumInsured = serializers.FloatField(source="sum_insured")
    premiumAmount = serializers.FloatField(source="premium_amount", required=False, default=0)
    validFrom = serializers.CharField(source="valid_from", required=False, allow_blank=True, default="")
    validTo = serializers.CharField(source="valid_to", required=False, allow_blank=True, default="")
    branchOrVault = serializers.CharField(source="branch_or_vault", required=False, allow_blank=True, default="Main Safe Vault")

    class Meta:
        model = InsurancePolicy
        fields = [
            "id", "policyNumber", "insurer", "policyType", "sumInsured", "premiumAmount",
            "validFrom", "validTo", "branchOrVault", "status", "notes", "created_at",
        ]


class ExhibitionEventSerializer(_OpsIdMixin):
    eventCode = serializers.CharField(source="event_code")
    startDate = serializers.CharField(source="start_date", required=False, allow_blank=True, default="")
    endDate = serializers.CharField(source="end_date", required=False, allow_blank=True, default="")
    memoNumbers = serializers.JSONField(source="memo_numbers", required=False, default=list)
    totalStockValue = serializers.FloatField(source="total_stock_value", required=False, default=0)
    soldAmount = serializers.FloatField(source="sold_amount", required=False, default=0)
    expensesAmount = serializers.FloatField(source="expenses_amount", required=False, default=0)

    class Meta:
        model = ExhibitionEvent
        fields = [
            "id", "eventCode", "title", "city", "venue", "startDate", "endDate",
            "memoNumbers", "totalStockValue", "soldAmount", "expensesAmount", "status", "notes", "created_at",
        ]


class TDSEntrySerializer(_OpsIdMixin):
    entryNumber = serializers.CharField(source="entry_number", required=False)
    deductionDate = serializers.CharField(source="deduction_date")
    sectionCode = serializers.CharField(source="section_code", required=False, default="194C")
    partyName = serializers.CharField(source="party_name")
    partyPan = serializers.CharField(source="party_pan", required=False, allow_blank=True, default="")
    grossAmount = serializers.FloatField(source="gross_amount")
    taxRatePct = serializers.FloatField(source="tax_rate_pct", required=False, default=1.0)
    taxDeductedAmount = serializers.FloatField(source="tax_deducted_amount", required=False, default=0)
    challanNumber = serializers.CharField(source="challan_number", required=False, allow_blank=True, default="")

    class Meta:
        model = TDSEntry
        fields = [
            "id", "entryNumber", "deductionDate", "sectionCode", "partyName", "partyPan",
            "grossAmount", "taxRatePct", "taxDeductedAmount", "challanNumber", "status", "notes", "created_at",
        ]

    def create(self, validated_data):
        from core.base import make_code
        validated_data.setdefault("entry_number", make_code("TDS"))
        gross = float(validated_data.get("gross_amount") or 0)
        rate = float(validated_data.get("tax_rate_pct") or 0)
        if not validated_data.get("tax_deducted_amount") and gross > 0 and rate > 0:
            validated_data["tax_deducted_amount"] = round(gross * rate / 100.0, 2)
        return super().create(validated_data)
