from decimal import Decimal
from django.db import transaction

from accounting.models import Expense
from billing.models import TaxInvoice
from core.base import make_code, now_iso
from inventory.models import BullionStock, DiamondLot, JewelleryStock, StockMovement
from karigar.models import PartyAccount, PartyLedgerEntry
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
from operations.serializers import (
    ApprovalMemoSerializer,
    BankStatementLineSerializer,
    BranchSerializer,
    EInvoiceRecordSerializer,
    EWayBillRecordSerializer,
    HallmarkingJobSerializer,
    JournalEntrySerializer,
    LedgerAccountSerializer,
    PurchaseOrderSerializer,
    PurchaseReceiptSerializer,
    RepairJobSerializer,
    SalesReturnSerializer,
    StockTransferSerializer,
    SupplierPaymentSerializer,
    SupplierSerializer,
)

RESOURCE_REGISTRY = {
    "branches": (Branch, BranchSerializer),
    "suppliers": (Supplier, SupplierSerializer),
    "purchase_orders": (PurchaseOrder, PurchaseOrderSerializer),
    "purchases": (PurchaseReceipt, PurchaseReceiptSerializer),
    "returns": (SalesReturn, SalesReturnSerializer),
    "repairs": (RepairJob, RepairJobSerializer),
    "transfers": (StockTransfer, StockTransferSerializer),
    "approval_memos": (ApprovalMemo, ApprovalMemoSerializer),
    "hallmarking_jobs": (HallmarkingJob, HallmarkingJobSerializer),
    "einvoices": (EInvoiceRecord, EInvoiceRecordSerializer),
    "ewaybill_records": (EWayBillRecord, EWayBillRecordSerializer),
    "accounts": (LedgerAccount, LedgerAccountSerializer),
    "journals": (JournalEntry, JournalEntrySerializer),
    "bank_lines": (BankStatementLine, BankStatementLineSerializer),
}

STOCK_CATEGORY_MAP = {
    "jewellery": JewelleryStock,
    "jewelry": JewelleryStock,
    "bullion": BullionStock,
    "diamonds": DiamondLot,
    "diamond": DiamondLot,
}


def _to_float(val, default=0.0):
    try:
        return float(val) if val is not None and val != "" else default
    except (TypeError, ValueError):
        return default


def _to_dec(val, default="0"):
    try:
        return Decimal(str(val)) if val not in (None, "") else Decimal(default)
    except Exception:
        return Decimal(default)


def _today_str():
    return now_iso()[:10]


def _get_object_by_pk(model, pk):
    if str(pk).isdigit():
        return model.objects.active().filter(pk=int(pk)).first()
    return None


def _get_stock_item(category, item_id):
    model = STOCK_CATEGORY_MAP.get((category or "jewellery").lower(), JewelleryStock)
    if str(item_id).isdigit():
        return model.objects.active().filter(pk=int(item_id)).first()
    return None


def _set_stock_status(category, item_id, status_val=None, location=None, pending_transfer_id=None, extra_updates=None):
    item = _get_stock_item(category, item_id)
    if not item:
        return None
    update_fields = ["updated_at"]
    if status_val is not None:
        item.status = status_val
        update_fields.append("status")
    if location is not None:
        item.location = location
        update_fields.append("location")
    if pending_transfer_id is not None:
        item.pending_transfer_id = pending_transfer_id
        update_fields.append("pending_transfer_id")
    if extra_updates:
        extra = dict(item.extra or {})
        extra.update(extra_updates)
        item.extra = extra
        update_fields.append("extra")
    item.save(update_fields=update_fields)
    return item


def _filter_queryset(model, query_params):
    qs = model.objects.active()
    if not query_params:
        return qs
    status = query_params.get("status")
    if status and hasattr(model, "status"):
        qs = qs.filter(status=status)
    category = query_params.get("category")
    if category and hasattr(model, "category"):
        qs = qs.filter(category__iexact=category)
    return qs


def list_operations_resource(resource, query_params=None):
    model, serializer_cls = RESOURCE_REGISTRY[resource]
    rows = serializer_cls(_filter_queryset(model, query_params), many=True).data
    return rows


def operations_desk():
    return {
        "branches": BranchSerializer(Branch.objects.active(), many=True).data,
        "suppliers": SupplierSerializer(Supplier.objects.active(), many=True).data,
        "purchaseOrders": PurchaseOrderSerializer(PurchaseOrder.objects.active(), many=True).data,
        "purchases": PurchaseReceiptSerializer(PurchaseReceipt.objects.active(), many=True).data,
        "returns": SalesReturnSerializer(SalesReturn.objects.active(), many=True).data,
        "repairs": RepairJobSerializer(RepairJob.objects.active(), many=True).data,
        "transfers": StockTransferSerializer(StockTransfer.objects.active(), many=True).data,
        "approvalMemos": ApprovalMemoSerializer(ApprovalMemo.objects.active(), many=True).data,
        "hallmarkingJobs": HallmarkingJobSerializer(HallmarkingJob.objects.active(), many=True).data,
        "einvoices": EInvoiceRecordSerializer(EInvoiceRecord.objects.active(), many=True).data,
        "ewaybillRecords": EWayBillRecordSerializer(EWayBillRecord.objects.active(), many=True).data,
        "finance": finance_summary(),
    }


def _extract_common_extra(payload, handled_keys):
    return {k: v for k, v in payload.items() if k not in handled_keys}


def _create_purchase_stock_items(receipt, items):
    cat = (receipt.category or "jewellery").lower()
    created_ids = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item_cat = (raw.get("category") or cat).lower()
        if item_cat in ("bullion", "gold"):
            stock = BullionStock.objects.create(
                batch_number=raw.get("batchNumber") or raw.get("batch_number") or make_code("BULL"),
                barcode=raw.get("barcode") or "",
                metal_type=raw.get("metalType") or raw.get("metal_type") or "24K Gold Bullion",
                purity_percentage=_to_dec(raw.get("purityPercentage") or raw.get("purity_percentage") or 99.9),
                weight_grams=_to_dec(raw.get("weightGrams") or raw.get("weight_grams") or 0),
                fine_weight_grams=_to_dec(raw.get("fineWeightGrams") or raw.get("fine_weight_grams") or raw.get("weightGrams") or 0),
                rate_per_gram=_to_dec(raw.get("ratePerGram") or raw.get("rate_per_gram") or 0),
                total_purchase_cost=_to_dec(raw.get("totalCost") or raw.get("totalPurchaseCost") or 0),
                entry_type="PURCHASE",
                supplier_name=receipt.supplier_name,
                voucher_number=receipt.receipt_number,
                location=raw.get("location") or "Main Safe Vault",
                status="IN_STOCK",
            )
            StockMovement.objects.create(
                category="bullion",
                item_id=str(stock.pk),
                sku_or_lot=stock.batch_number,
                movement_type="PURCHASE_INWARD",
                weight_delta=stock.weight_grams,
                reference_number=receipt.receipt_number,
                note=f"Purchase receipt {receipt.receipt_number}",
            )
            created_ids.append(str(stock.pk))
        elif item_cat in ("diamonds", "diamond"):
            carats = _to_dec(raw.get("totalCarats") or raw.get("total_carats") or raw.get("carats") or 0)
            pieces = int(_to_float(raw.get("totalPieces") or raw.get("total_pieces") or raw.get("pieces") or 0))
            stock = DiamondLot.objects.create(
                lot_number=raw.get("lotNumber") or raw.get("lot_number") or make_code("DIA"),
                barcode=raw.get("barcode") or "",
                classification=raw.get("classification") or "Lab Grown CVD",
                shape=raw.get("shape") or "Round",
                color=raw.get("color") or "",
                clarity=raw.get("clarity") or "",
                sieve_size=raw.get("sieveSize") or raw.get("sieve_size") or "",
                total_carats=carats,
                available_carats=carats,
                total_pieces=pieces,
                available_pieces=pieces,
                rate_per_carat=_to_dec(raw.get("ratePerCarat") or raw.get("rate_per_carat") or 0),
                location=raw.get("location") or "Diamond Safe",
                status="IN_STOCK",
            )
            StockMovement.objects.create(
                category="diamonds",
                item_id=str(stock.pk),
                sku_or_lot=stock.lot_number,
                movement_type="PURCHASE_INWARD",
                carats_delta=stock.total_carats,
                reference_number=receipt.receipt_number,
                note=f"Purchase receipt {receipt.receipt_number}",
            )
            created_ids.append(str(stock.pk))
        else:
            stock = JewelleryStock.objects.create(
                sku=raw.get("sku") or make_code("JWL"),
                tag_number=raw.get("tagNumber") or raw.get("tag_number") or "",
                barcode=raw.get("barcode") or "",
                title=raw.get("title") or raw.get("name") or "Purchased Jewellery",
                category=raw.get("jewelleryCategory") or raw.get("subCategory") or "Rings",
                gold_purity=raw.get("goldPurity") or raw.get("gold_purity") or "18K",
                gross_weight_grams=_to_dec(raw.get("grossWeightGrams") or raw.get("gross_weight_grams") or 0),
                net_weight_grams=_to_dec(raw.get("netWeightGrams") or raw.get("net_weight_grams") or 0),
                diamond_carats=_to_dec(raw.get("diamondCarats") or raw.get("diamond_carats") or 0),
                diamond_pieces=int(_to_float(raw.get("diamondPieces") or raw.get("diamond_pieces") or 0)),
                cost_price=_to_dec(raw.get("costPrice") or raw.get("cost_price") or 0),
                selling_price=_to_dec(raw.get("sellingPrice") or raw.get("selling_price") or 0),
                location=raw.get("location") or "Main Safe Vault",
                status="IN_STOCK",
            )
            StockMovement.objects.create(
                category="jewellery",
                item_id=str(stock.pk),
                sku_or_lot=stock.sku,
                movement_type="PURCHASE_INWARD",
                weight_delta=stock.net_weight_grams,
                carats_delta=stock.diamond_carats,
                reference_number=receipt.receipt_number,
                note=f"Purchase receipt {receipt.receipt_number}",
            )
            created_ids.append(str(stock.pk))
    return created_ids


@transaction.atomic
def create_operations_resource(resource, payload):
    data = dict(payload or {})

    if resource == "branches":
        code = (data.get("code") or make_code("BR")).strip().upper()
        obj = Branch.objects.create(
            code=code,
            name=data.get("name") or code,
            branch_type=data.get("branchType") or data.get("branch_type") or "SHOWROOM",
            phone=data.get("phone") or "",
            address=data.get("address") or "",
            city=data.get("city") or "",
            gstin=data.get("gstin") or "",
            manager_name=data.get("managerName") or data.get("manager_name") or "",
            status=data.get("status") or "ACTIVE",
            extra=data.get("extra") or {},
        )
        return BranchSerializer(obj).data

    if resource == "suppliers":
        obj = Supplier.objects.create(
            name=data.get("name") or "Supplier",
            supplier_type=data.get("supplierType") or data.get("supplier_type") or "GOLD_BULLION",
            phone=data.get("phone") or "",
            email=data.get("email") or "",
            address=data.get("address") or "",
            gstin=data.get("gstin") or "",
            balance_due=_to_dec(data.get("balanceDue") or data.get("balance_due") or 0),
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        return SupplierSerializer(obj).data

    if resource == "purchase_orders":
        supplier = _get_object_by_pk(Supplier, data.get("supplierId") or data.get("supplier_id") or "")
        obj = PurchaseOrder.objects.create(
            po_number=data.get("poNumber") or data.get("po_number") or make_code("PO"),
            supplier=supplier,
            supplier_name=data.get("supplierName") or data.get("supplier_name") or (supplier.name if supplier else ""),
            category=data.get("category") or "JEWELLERY",
            order_date=data.get("orderDate") or data.get("order_date") or _today_str(),
            expected_date=data.get("expectedDate") or data.get("expected_date") or "",
            total_amount=_to_dec(data.get("totalAmount") or data.get("total_amount") or 0),
            status=data.get("status") or "OPEN",
            items=data.get("items") or [],
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        return PurchaseOrderSerializer(obj).data

    if resource == "purchases":
        supplier = _get_object_by_pk(Supplier, data.get("supplierId") or data.get("supplier_id") or "")
        if supplier:
            supplier = Supplier.objects.select_for_update().get(pk=supplier.pk)
        po = _get_object_by_pk(PurchaseOrder, data.get("purchaseOrderId") or data.get("purchase_order_id") or "")
        total_amount = _to_dec(data.get("totalAmount") or data.get("total_amount") or 0)
        paid_amount = _to_dec(data.get("paidAmount") or data.get("paid_amount") or 0)
        receipt = PurchaseReceipt.objects.create(
            receipt_number=data.get("receiptNumber") or data.get("receipt_number") or make_code("GRN"),
            purchase_order=po,
            supplier=supplier,
            supplier_name=data.get("supplierName") or data.get("supplier_name") or (supplier.name if supplier else ""),
            category=data.get("category") or "jewellery",
            receipt_date=data.get("receiptDate") or data.get("receipt_date") or _today_str(),
            total_amount=total_amount,
            paid_amount=paid_amount,
            payment_mode=data.get("paymentMode") or data.get("payment_mode") or "Bank Transfer",
            items=data.get("items") or [],
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        if supplier and total_amount > paid_amount:
            supplier.balance_due = supplier.balance_due + (total_amount - paid_amount)
            supplier.save(update_fields=["balance_due", "updated_at"])
        if po and po.status != "RECEIVED":
            po.status = "RECEIVED"
            po.save(update_fields=["status", "updated_at"])
        created_stock_ids = _create_purchase_stock_items(receipt, receipt.items or [])
        if created_stock_ids:
            extra = dict(receipt.extra or {})
            extra["createdStockIds"] = created_stock_ids
            receipt.extra = extra
            receipt.save(update_fields=["extra", "updated_at"])
        return PurchaseReceiptSerializer(receipt).data

    if resource == "returns":
        invoice = _get_object_by_pk(TaxInvoice, data.get("invoiceId") or data.get("invoice_id") or "")
        qc_status = data.get("qcStatus") or data.get("qc_status") or "PENDING_QC"
        restock_cat = data.get("restockCategory") or data.get("restock_category") or "jewellery"
        restock_item_id = str(data.get("restockItemId") or data.get("restock_item_id") or "")
        restocked = False
        if qc_status == "PASSED" and restock_item_id:
            if _set_stock_status(restock_cat, restock_item_id, status_val="IN_STOCK"):
                restocked = True
                StockMovement.objects.create(
                    category=restock_cat,
                    item_id=restock_item_id,
                    movement_type="RETURN_RESTOCK",
                    note="Customer return passed QC",
                )
        obj = SalesReturn.objects.create(
            return_number=data.get("returnNumber") or data.get("return_number") or make_code("RET"),
            invoice=invoice,
            invoice_number=data.get("invoiceNumber") or data.get("invoice_number") or (invoice.invoice_number if invoice else ""),
            customer_name=data.get("customerName") or data.get("customer_name") or (invoice.customer_name if invoice else ""),
            return_date=data.get("returnDate") or data.get("return_date") or _today_str(),
            refund_amount=_to_dec(data.get("refundAmount") or data.get("refund_amount") or 0),
            qc_status=qc_status,
            restock_category=restock_cat,
            restock_item_id=restock_item_id,
            restocked=restocked,
            reason=data.get("reason") or "",
            items=data.get("items") or [],
            extra=data.get("extra") or {},
        )
        return SalesReturnSerializer(obj).data

    if resource == "repairs":
        obj = RepairJob.objects.create(
            repair_number=data.get("repairNumber") or data.get("repair_number") or make_code("REP"),
            customer_name=data.get("customerName") or data.get("customer_name") or "",
            customer_phone=data.get("customerPhone") or data.get("customer_phone") or "",
            item_description=data.get("itemDescription") or data.get("item_description") or "",
            received_weight_grams=_to_dec(data.get("receivedWeightGrams") or data.get("received_weight_grams") or 0),
            estimated_cost=_to_dec(data.get("estimatedCost") or data.get("estimated_cost") or 0),
            status=data.get("status") or "RECEIVED",
            received_date=data.get("receivedDate") or data.get("received_date") or _today_str(),
            due_date=data.get("dueDate") or data.get("due_date") or "",
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        return RepairJobSerializer(obj).data

    if resource == "transfers":
        category = data.get("category") or "jewellery"
        item_id = str(data.get("itemId") or data.get("item_id") or "")
        obj = StockTransfer.objects.create(
            transfer_number=data.get("transferNumber") or data.get("transfer_number") or make_code("TRF"),
            from_branch=data.get("fromBranch") or data.get("from_branch") or "",
            to_branch=data.get("toBranch") or data.get("to_branch") or "",
            category=category,
            item_id=item_id,
            item_label=data.get("itemLabel") or data.get("item_label") or "",
            status="IN_TRANSIT",
            transfer_date=data.get("transferDate") or data.get("transfer_date") or _today_str(),
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        if item_id:
            _set_stock_status(category, item_id, status_val="IN_TRANSIT", pending_transfer_id=str(obj.pk))
        return StockTransferSerializer(obj).data

    if resource == "approval_memos":
        category = data.get("category") or "jewellery"
        item_id = str(data.get("itemId") or data.get("item_id") or "")
        obj = ApprovalMemo.objects.create(
            memo_number=data.get("memoNumber") or data.get("memo_number") or make_code("MEMO"),
            customer_name=data.get("customerName") or data.get("customer_name") or "",
            customer_phone=data.get("customerPhone") or data.get("customer_phone") or "",
            category=category,
            item_id=item_id,
            item_label=data.get("itemLabel") or data.get("item_label") or "",
            issue_date=data.get("issueDate") or data.get("issue_date") or _today_str(),
            due_date=data.get("dueDate") or data.get("due_date") or "",
            status="OPEN",
            items=data.get("items") or [],
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        if item_id:
            _set_stock_status(category, item_id, status_val="ON_APPROVAL", extra_updates={"memoId": str(obj.pk)})
        return ApprovalMemoSerializer(obj).data

    if resource == "hallmarking_jobs":
        category = data.get("category") or "jewellery"
        item_id = str(data.get("itemId") or data.get("item_id") or "")
        obj = HallmarkingJob.objects.create(
            job_number=data.get("jobNumber") or data.get("job_number") or make_code("HMK"),
            center_name=data.get("centerName") or data.get("center_name") or "BIS Hallmarking Centre",
            category=category,
            item_id=item_id,
            item_label=data.get("itemLabel") or data.get("item_label") or "",
            huid=data.get("huid") or "",
            hallmark_number=data.get("hallmarkNumber") or data.get("hallmark_number") or "",
            status=data.get("status") or "SENT",
            sent_date=data.get("sentDate") or data.get("sent_date") or _today_str(),
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        if item_id:
            _set_stock_status(category, item_id, extra_updates={"hallmarkingJobId": str(obj.pk)})
        return HallmarkingJobSerializer(obj).data

    if resource == "ewaybill_records":
        obj = EWayBillRecord.objects.create(
            ewb_number=data.get("ewbNumber") or data.get("ewb_number") or make_code("EWB"),
            invoice_number=data.get("invoiceNumber") or data.get("invoice_number") or "",
            transporter_name=data.get("transporterName") or data.get("transporter_name") or "",
            vehicle_number=data.get("vehicleNumber") or data.get("vehicle_number") or "",
            from_place=data.get("fromPlace") or data.get("from_place") or "",
            to_place=data.get("toPlace") or data.get("to_place") or "",
            distance_km=int(_to_float(data.get("distanceKm") or data.get("distance_km") or 0)),
            status=data.get("status") or "GENERATED",
            valid_upto=data.get("validUpto") or data.get("valid_upto") or "",
            extra=data.get("extra") or {},
        )
        return EWayBillRecordSerializer(obj).data

    if resource == "accounts":
        obj = LedgerAccount.objects.create(
            code=(data.get("code") or make_code("ACC")).strip().upper(),
            name=data.get("name") or "Ledger Account",
            account_type=(data.get("accountType") or data.get("account_type") or "ASSET").upper(),
            opening_balance=_to_dec(data.get("openingBalance") or data.get("opening_balance") or 0),
            is_system=bool(data.get("isSystem", False)),
            extra=data.get("extra") or {},
        )
        return LedgerAccountSerializer(obj).data

    if resource == "journals":
        lines = data.get("lines") or []
        total_debit = sum(_to_dec(line.get("debit") or 0) for line in lines if isinstance(line, dict))
        total_credit = sum(_to_dec(line.get("credit") or 0) for line in lines if isinstance(line, dict))
        if round(float(total_debit), 2) != round(float(total_credit), 2):
            raise ValueError("Journal entry total debit must equal total credit.")
        obj = JournalEntry.objects.create(
            entry_number=data.get("entryNumber") or data.get("entry_number") or make_code("JRN"),
            entry_date=data.get("entryDate") or data.get("entry_date") or _today_str(),
            narration=data.get("narration") or "",
            source_kind=data.get("sourceKind") or data.get("source_kind") or "MANUAL",
            source_id=str(data.get("sourceId") or data.get("source_id") or ""),
            lines=lines,
            total_debit=total_debit,
            total_credit=total_credit,
            extra=data.get("extra") or {},
        )
        return JournalEntrySerializer(obj).data

    if resource == "bank_lines":
        obj = BankStatementLine.objects.create(
            statement_date=data.get("statementDate") or data.get("statement_date") or _today_str(),
            bank_account=data.get("bankAccount") or data.get("bank_account") or "Primary Current Account",
            reference=data.get("reference") or "",
            description=data.get("description") or "",
            debit=_to_dec(data.get("debit") or 0),
            credit=_to_dec(data.get("credit") or 0),
            matched=bool(data.get("matched", False)),
            matched_source_kind=data.get("matchedSourceKind") or data.get("matched_source_kind") or "",
            matched_source_id=str(data.get("matchedSourceId") or data.get("matched_source_id") or ""),
            extra=data.get("extra") or {},
        )
        return BankStatementLineSerializer(obj).data

    if resource == "einvoices":
        invoice = _get_object_by_pk(TaxInvoice, data.get("invoiceId") or data.get("invoice_id") or "")
        obj = EInvoiceRecord.objects.create(
            invoice=invoice,
            invoice_number=data.get("invoiceNumber") or data.get("invoice_number") or (invoice.invoice_number if invoice else ""),
            irn=data.get("irn") or "",
            ack_no=data.get("ackNo") or data.get("ack_no") or "",
            ack_date=data.get("ackDate") or data.get("ack_date") or now_iso(),
            status=data.get("status") or "REGISTERED",
            payload=data.get("payload") or data,
        )
        return EInvoiceRecordSerializer(obj).data

    raise ValueError(f"Unsupported resource: {resource}")


def _apply_updates(obj, field_map, data):
    changed = ["updated_at"]
    for src_keys, attr, conv in field_map:
        for key in src_keys:
            if key in data:
                setattr(obj, attr, conv(data[key]) if conv else data[key])
                changed.append(attr)
                break
    obj.save(update_fields=changed)


@transaction.atomic
def update_operations_resource(resource, pk, action=None, payload=None):
    data = dict(payload or {})
    model, serializer_cls = RESOURCE_REGISTRY[resource]
    obj = _get_object_by_pk(model, pk)
    if not obj:
        return None

    if resource == "approval_memos" and action == "close":
        obj.status = data.get("status") or "CLOSED"
        obj.closed_at = now_iso()
        obj.save(update_fields=["status", "closed_at", "updated_at"])
        if obj.item_id:
            _set_stock_status(obj.category, obj.item_id, status_val="IN_STOCK", extra_updates={"memoId": ""})
        return serializer_cls(obj).data

    if resource == "transfers" and action == "receive":
        obj.status = "RECEIVED"
        obj.received_at = now_iso()
        obj.save(update_fields=["status", "received_at", "updated_at"])
        if obj.item_id:
            _set_stock_status(
                obj.category,
                obj.item_id,
                status_val="IN_STOCK",
                location=obj.to_branch or None,
                pending_transfer_id="",
            )
        return serializer_cls(obj).data

    if resource == "returns":
        _apply_updates(
            obj,
            [
                (["qcStatus", "qc_status"], "qc_status", None),
                (["refundAmount", "refund_amount"], "refund_amount", _to_dec),
                (["restockCategory", "restock_category"], "restock_category", None),
                (["restockItemId", "restock_item_id"], "restock_item_id", str),
                (["reason"], "reason", None),
            ],
            data,
        )
        if obj.qc_status == "PASSED" and not obj.restocked and obj.restock_item_id:
            if _set_stock_status(obj.restock_category, obj.restock_item_id, status_val="IN_STOCK"):
                obj.restocked = True
                obj.save(update_fields=["restocked", "updated_at"])
                StockMovement.objects.create(
                    category=obj.restock_category,
                    item_id=obj.restock_item_id,
                    movement_type="RETURN_RESTOCK",
                    note=f"Return {obj.return_number} passed QC",
                )
        return serializer_cls(obj).data

    generic_maps = {
        "branches": [
            (["name"], "name", None), (["branchType", "branch_type"], "branch_type", None),
            (["phone"], "phone", None), (["address"], "address", None),
            (["city"], "city", None), (["gstin"], "gstin", None),
            (["managerName", "manager_name"], "manager_name", None), (["status"], "status", None),
        ],
        "suppliers": [
            (["name"], "name", None), (["supplierType", "supplier_type"], "supplier_type", None),
            (["phone"], "phone", None), (["email"], "email", None),
            (["address"], "address", None), (["gstin"], "gstin", None),
            (["balanceDue", "balance_due"], "balance_due", _to_dec), (["notes"], "notes", None),
        ],
        "purchase_orders": [
            (["status"], "status", None), (["expectedDate", "expected_date"], "expected_date", None),
            (["totalAmount", "total_amount"], "total_amount", _to_dec), (["items"], "items", None),
            (["notes"], "notes", None),
        ],
        "repairs": [
            (["status"], "status", None), (["dueDate", "due_date"], "due_date", None),
            (["estimatedCost", "estimated_cost"], "estimated_cost", _to_dec), (["notes"], "notes", None),
        ],
        "hallmarking_jobs": [
            (["status"], "status", None), (["huid"], "huid", None),
            (["hallmarkNumber", "hallmark_number"], "hallmark_number", None), (["notes"], "notes", None),
        ],
        "approval_memos": [(["status"], "status", None), (["dueDate", "due_date"], "due_date", None), (["notes"], "notes", None)],
        "transfers": [(["status"], "status", None), (["notes"], "notes", None)],
        "ewaybill_records": [
            (["status"], "status", None), (["vehicleNumber", "vehicle_number"], "vehicle_number", None),
            (["validUpto", "valid_upto"], "valid_upto", None),
        ],
        "accounts": [
            (["name"], "name", None), (["accountType", "account_type"], "account_type", None),
            (["openingBalance", "opening_balance"], "opening_balance", _to_dec),
        ],
        "bank_lines": [
            (["matched"], "matched", bool),
            (["matchedSourceKind", "matched_source_kind"], "matched_source_kind", None),
            (["matchedSourceId", "matched_source_id"], "matched_source_id", str),
        ],
        "einvoices": [
            (["irn"], "irn", None), (["ackNo", "ack_no"], "ack_no", None),
            (["ackDate", "ack_date"], "ack_date", None), (["status"], "status", None),
            (["payload"], "payload", None),
        ],
    }

    if resource in generic_maps:
        _apply_updates(obj, generic_maps[resource], data)
        if resource == "hallmarking_jobs" and obj.item_id and (obj.huid or obj.hallmark_number):
            item = _get_stock_item(obj.category, obj.item_id)
            if item and hasattr(item, "huid"):
                item.huid = obj.huid or item.huid
                item.hallmark_number = obj.hallmark_number or item.hallmark_number
                item.save(update_fields=["huid", "hallmark_number", "updated_at"])
        return serializer_cls(obj).data

    return serializer_cls(obj).data


def delete_operations_resource(resource, pk):
    model, _ = RESOURCE_REGISTRY[resource]
    obj = _get_object_by_pk(model, pk)
    if not obj:
        return False
    obj.is_active = False
    obj.save(update_fields=["is_active", "updated_at"])
    return True


def update_item_huid(category, pk, payload):
    item = _get_stock_item(category, pk)
    if not item:
        return None
    huid = (payload or {}).get("huid") or ""
    hallmark_number = (payload or {}).get("hallmarkNumber") or (payload or {}).get("hallmark_number") or ""
    if hasattr(item, "huid"):
        item.huid = huid
        if hallmark_number:
            item.hallmark_number = hallmark_number
        item.save(update_fields=["huid", "hallmark_number", "updated_at"])
    else:
        extra = dict(item.extra or {})
        extra["huid"] = huid
        if hallmark_number:
            extra["hallmarkNumber"] = hallmark_number
        item.extra = extra
        item.save(update_fields=["extra", "updated_at"])
    return {"id": str(item.pk), "category": category, "huid": huid, "hallmarkNumber": hallmark_number}


@transaction.atomic
def record_supplier_payment(supplier_pk, payload):
    if not str(supplier_pk).isdigit():
        return None
    supplier = Supplier.objects.active().select_for_update().filter(pk=int(supplier_pk)).first()
    if not supplier:
        return None

    data = dict(payload or {})
    amount = _to_dec(data.get("amount") or 0)
    if amount <= 0:
        raise ValueError("Payment amount must be greater than zero.")

    voucher_no = data.get("voucherNo") or data.get("voucher_no") or make_code("SUPP")
    payment_date = data.get("paymentDate") or data.get("payment_date") or _today_str()
    payment_mode = data.get("paymentMode") or data.get("payment_mode") or "Bank Transfer"

    payment = SupplierPayment.objects.create(
        voucher_no=voucher_no,
        supplier=supplier,
        supplier_name=supplier.name,
        amount=amount,
        payment_date=payment_date,
        payment_mode=payment_mode,
        reference_number=data.get("referenceNumber") or data.get("reference_number") or "",
        notes=data.get("notes") or "",
    )

    supplier.balance_due = max(Decimal("0.00"), supplier.balance_due - amount)
    supplier.save(update_fields=["balance_due", "updated_at"])

    party = PartyAccount.objects.active().filter(name__iexact=supplier.name).first()
    PartyLedgerEntry.objects.create(
        voucher_no=voucher_no,
        party=party,
        party_name=supplier.name,
        party_type=party.party_type if party else "BULLION_SUPPLIER",
        entry_date=payment_date,
        category="SUPPLIER_PAYMENT",
        transaction_type="DEBIT",
        amount=amount,
        payment_mode=payment_mode,
        description=f"Supplier payment {voucher_no} to {supplier.name}",
        notes=data.get("notes") or "",
    )

    return {
        "payment": SupplierPaymentSerializer(payment).data,
        "supplier": SupplierSerializer(supplier).data,
    }


def _find_invoice(invoice_id):
    if str(invoice_id).isdigit():
        inv = TaxInvoice.objects.active().filter(pk=int(invoice_id)).first()
        if inv:
            return inv
    return TaxInvoice.objects.active().filter(invoice_number=str(invoice_id)).first()


def preview_einvoice(invoice_id):
    invoice = _find_invoice(invoice_id)
    if not invoice:
        return None
    existing = EInvoiceRecord.objects.active().filter(invoice=invoice).first()
    return {
        "invoiceId": str(invoice.pk),
        "invoiceNumber": invoice.invoice_number,
        "invoiceDate": invoice.invoice_date,
        "customerName": invoice.customer_name,
        "customerGstin": invoice.customer_gstin,
        "taxableAmount": float(invoice.taxable_amount),
        "gstAmount": float(invoice.gst_amount),
        "totalAmount": float(invoice.total_amount),
        "items": invoice.items,
        "registered": bool(existing),
        "einvoice": EInvoiceRecordSerializer(existing).data if existing else None,
    }


@transaction.atomic
def register_einvoice(invoice_id, payload):
    invoice = _find_invoice(invoice_id)
    if not invoice:
        return None
    data = dict(payload or {})
    irn = data.get("irn") or f"IRN-{invoice.invoice_number}-{make_code('GST')[-6:]}"
    ack_no = data.get("ackNo") or data.get("ack_no") or make_code("ACK")
    ack_date = data.get("ackDate") or data.get("ack_date") or now_iso()

    record, _ = EInvoiceRecord.objects.update_or_create(
        invoice=invoice,
        defaults={
            "invoice_number": invoice.invoice_number,
            "irn": irn,
            "ack_no": ack_no,
            "ack_date": ack_date,
            "status": "REGISTERED",
            "payload": data,
            "is_active": True,
        },
    )
    meta = dict(invoice.metadata or {})
    meta["einvoice"] = {"irn": irn, "ackNo": ack_no, "ackDate": ack_date, "status": "REGISTERED"}
    invoice.metadata = meta
    invoice.save(update_fields=["metadata", "updated_at"])
    return EInvoiceRecordSerializer(record).data


def finance_summary():
    accounts = list(LedgerAccount.objects.active())
    journals = list(JournalEntry.objects.active())
    bank_lines = list(BankStatementLine.objects.active())

    balances = {
        acc.code: {
            "id": str(acc.pk),
            "code": acc.code,
            "name": acc.name,
            "accountType": acc.account_type,
            "debit": float(acc.opening_balance) if float(acc.opening_balance) > 0 else 0.0,
            "credit": abs(float(acc.opening_balance)) if float(acc.opening_balance) < 0 else 0.0,
        }
        for acc in accounts
    }

    for entry in journals:
        for line in entry.lines or []:
            if not isinstance(line, dict):
                continue
            code = str(line.get("accountCode") or line.get("code") or "MISC")
            bucket = balances.setdefault(
                code,
                {
                    "id": "",
                    "code": code,
                    "name": line.get("accountName") or code,
                    "accountType": "ASSET",
                    "debit": 0.0,
                    "credit": 0.0,
                },
            )
            bucket["debit"] += _to_float(line.get("debit") or 0)
            bucket["credit"] += _to_float(line.get("credit") or 0)

    trial_balance = []
    for row in balances.values():
        net = round(row["debit"] - row["credit"], 2)
        trial_balance.append({**row, "netBalance": net})

    unmatched_lines = BankStatementLineSerializer([b for b in bank_lines if not b.matched], many=True).data
    posted_keys = set(PostedFinanceSource.objects.values_list("source_kind", "source_id"))

    linked_activity = []
    for inv in TaxInvoice.objects.active().order_by("-id")[:25]:
        linked_activity.append({
            "kind": "invoice",
            "id": str(inv.pk),
            "reference": inv.invoice_number,
            "date": inv.invoice_date,
            "amount": float(inv.total_amount),
            "description": f"Sales invoice for {inv.customer_name}",
            "posted": ("invoice", str(inv.pk)) in posted_keys,
        })
    for pur in PurchaseReceipt.objects.active().order_by("-id")[:25]:
        linked_activity.append({
            "kind": "purchase",
            "id": str(pur.pk),
            "reference": pur.receipt_number,
            "date": pur.receipt_date,
            "amount": float(pur.total_amount),
            "description": f"Purchase receipt from {pur.supplier_name}",
            "posted": ("purchase", str(pur.pk)) in posted_keys,
        })
    for exp in Expense.objects.active().order_by("-id")[:25]:
        linked_activity.append({
            "kind": "expense",
            "id": str(exp.pk),
            "reference": exp.title,
            "date": str(exp.expense_date),
            "amount": float(exp.amount),
            "description": f"{exp.category}: {exp.paid_to}",
            "posted": ("expense", str(exp.pk)) in posted_keys,
        })

    return {
        "accountsCount": len(accounts),
        "journalsCount": len(journals),
        "bankLinesCount": len(bank_lines),
        "unmatchedBankLinesCount": len(unmatched_lines),
        "unmatchedBankLines": unmatched_lines,
        "trialBalance": trial_balance,
        "linkedActivity": linked_activity,
        "counts": {
            "invoices": TaxInvoice.objects.active().count(),
            "purchases": PurchaseReceipt.objects.active().count(),
            "expenses": Expense.objects.active().count(),
            "ledgers": PartyLedgerEntry.objects.active().count(),
            "journals": len(journals),
        },
    }


@transaction.atomic
def post_finance_source(kind, source_id):
    normalized_kind = (kind or "").strip().lower()
    src_id = str(source_id)
    if PostedFinanceSource.objects.filter(source_kind=normalized_kind, source_id=src_id).exists():
        raise ValueError(f"{normalized_kind}:{src_id} has already been posted to the general ledger.")

    pk_int = int(src_id) if src_id.isdigit() else None
    if pk_int is None:
        return None

    amount = Decimal("0.00")
    entry_date = _today_str()
    narration = ""
    debit_acc = ("1000", "Cash / Bank")
    credit_acc = ("4000", "Sales Revenue")

    if normalized_kind == "invoice":
        inv = TaxInvoice.objects.active().filter(pk=pk_int).first()
        if not inv:
            return None
        amount = inv.total_amount
        entry_date = inv.invoice_date or _today_str()
        narration = f"Posted sales invoice {inv.invoice_number} ({inv.customer_name})"
        debit_acc = ("1100", "Accounts Receivable")
        credit_acc = ("4000", "Sales Revenue")
    elif normalized_kind == "purchase":
        pur = PurchaseReceipt.objects.active().filter(pk=pk_int).first()
        if not pur:
            return None
        amount = pur.total_amount
        entry_date = pur.receipt_date or _today_str()
        narration = f"Posted purchase {pur.receipt_number} ({pur.supplier_name})"
        debit_acc = ("1400", "Inventory Asset")
        credit_acc = ("2000", "Accounts Payable")
    elif normalized_kind == "expense":
        exp = Expense.objects.active().filter(pk=pk_int).first()
        if not exp:
            return None
        amount = exp.amount
        entry_date = str(exp.expense_date)
        narration = f"Posted expense {exp.title}"
        debit_acc = ("5100", f"Expense - {exp.category}")
        credit_acc = ("1000", "Cash / Bank")
    elif normalized_kind == "ledger":
        led = PartyLedgerEntry.objects.active().filter(pk=pk_int).first()
        if not led:
            return None
        amount = led.amount
        entry_date = led.entry_date or _today_str()
        narration = f"Posted ledger entry {led.voucher_no} ({led.party_name})"
        debit_acc = ("1200", "Party Ledger Control")
        credit_acc = ("1000", "Cash / Bank")
    else:
        raise ValueError(f"Unsupported source kind: {kind}")

    lines = [
        {"accountCode": debit_acc[0], "accountName": debit_acc[1], "debit": float(amount), "credit": 0.0},
        {"accountCode": credit_acc[0], "accountName": credit_acc[1], "debit": 0.0, "credit": float(amount)},
    ]
    journal = JournalEntry.objects.create(
        entry_number=make_code("JRN"),
        entry_date=entry_date,
        narration=narration,
        source_kind=normalized_kind,
        source_id=src_id,
        lines=lines,
        total_debit=amount,
        total_credit=amount,
    )
    PostedFinanceSource.objects.create(
        source_kind=normalized_kind,
        source_id=src_id,
        journal_entry=journal,
    )
    return JournalEntrySerializer(journal).data
