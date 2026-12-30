from decimal import Decimal
from django.db import transaction
from django.db.models import Q

from accounting.models import Expense
from billing.models import TaxInvoice
from core.base import make_code, now_iso
from core.metals import market_discount_extra


def _free_code(model, field, value, label):
    """A typed stock code, refused when another active item already uses it."""
    from rest_framework import serializers as drf_serializers

    value = str(value or "").strip()
    if value and model.objects.active().filter(**{f"{field}__iexact": value}).exists():
        raise drf_serializers.ValidationError({field: f"{label} {value} is already used by another item."})
    return value
from inventory.models import BullionStock, DiamondLot, JewelleryStock, StockMovement
from inventory.serializers import JewelleryStockSerializer
from karigar.models import PartyAccount, PartyLedgerEntry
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
    PostedFinanceSource,
    PurchaseOrder,
    PurchaseReceipt,
    RepairJob,
    SalesReturn,
    StockTransfer,
    Supplier,
    SupplierPayment,
    TDSEntry,
)
from operations.serializers import (
    ApprovalMemoSerializer,
    BankStatementLineSerializer,
    BranchSerializer,
    EInvoiceRecordSerializer,
    EWayBillRecordSerializer,
    ExhibitionEventSerializer,
    HallmarkingJobSerializer,
    InsurancePolicySerializer,
    JournalEntrySerializer,
    LedgerAccountSerializer,
    PurchaseOrderSerializer,
    PurchaseReceiptSerializer,
    RepairJobSerializer,
    SalesReturnSerializer,
    StockTransferSerializer,
    SupplierPaymentSerializer,
    SupplierSerializer,
    TDSEntrySerializer,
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
    "insurance_policies": (InsurancePolicy, InsurancePolicySerializer),
    "exhibition_events": (ExhibitionEvent, ExhibitionEventSerializer),
    "tds_entries": (TDSEntry, TDSEntrySerializer),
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


def _purchase_returns_list():
    from operations.purchase_returns import list_purchase_returns

    return list_purchase_returns()


def operations_desk():
    return {
        "branches": BranchSerializer(Branch.objects.active(), many=True).data,
        "suppliers": SupplierSerializer(Supplier.objects.active(), many=True).data,
        "supplierPayments": SupplierPaymentSerializer(SupplierPayment.objects.active(), many=True).data,
        "purchaseOrders": PurchaseOrderSerializer(PurchaseOrder.objects.active(), many=True).data,
        "purchases": PurchaseReceiptSerializer(PurchaseReceipt.objects.active(), many=True).data,
        "returns": SalesReturnSerializer(SalesReturn.objects.active(), many=True).data,
        "purchaseReturns": _purchase_returns_list(),
        "repairs": RepairJobSerializer(RepairJob.objects.active(), many=True).data,
        "transfers": StockTransferSerializer(StockTransfer.objects.active(), many=True).data,
        "approvalMemos": ApprovalMemoSerializer(ApprovalMemo.objects.active(), many=True).data,
        "hallmarkingJobs": HallmarkingJobSerializer(HallmarkingJob.objects.active(), many=True).data,
        "einvoices": EInvoiceRecordSerializer(EInvoiceRecord.objects.active(), many=True).data,
        "ewaybillRecords": EWayBillRecordSerializer(EWayBillRecord.objects.active(), many=True).data,
        "insurancePolicies": InsurancePolicySerializer(InsurancePolicy.objects.active(), many=True).data,
        "exhibitionEvents": ExhibitionEventSerializer(ExhibitionEvent.objects.active(), many=True).data,
        "tdsEntries": TDSEntrySerializer(TDSEntry.objects.active(), many=True).data,
        "accounts": LedgerAccountSerializer(LedgerAccount.objects.active(), many=True).data,
        "journals": JournalEntrySerializer(JournalEntry.objects.active(), many=True).data,
        "bankLines": BankStatementLineSerializer(BankStatementLine.objects.active(), many=True).data,
        "auditLog": [],
        "finance": finance_summary(),
    }


def _extract_common_extra(payload, handled_keys):
    return {k: v for k, v in payload.items() if k not in handled_keys}


def party_for_supplier(supplier):
    """The Artisans & Party Ledgers account behind a supplier: the linked
    party (supplier_sync), else a party with the same name or firm name."""
    if not supplier:
        return None
    party_id = str((supplier.extra or {}).get("partyId") or "")
    if party_id.isdigit():
        party = PartyAccount.objects.active().filter(pk=int(party_id)).first()
        if party:
            return party
    name = (supplier.name or "").strip()
    return PartyAccount.objects.active().filter(Q(name__iexact=name) | Q(firm_name__iexact=name)).first() if name else None


def _is_silver_line(raw):
    from core.metals import SILVER, norm_metal

    cat = str(raw.get("category") or "").lower()
    return cat == "silver" or norm_metal(raw.get("metal"), default="") == SILVER or "SILVER" in str(raw.get("metalType") or "").upper()


def _purchase_summary(items, silver=None):
    """Carats / grams bought and a one-line description of a purchase bill.
    Gold grams are returned; silver grams are added to `silver` (a list) when given."""
    carats = Decimal("0"); pieces = 0; grams = Decimal("0"); parts = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        cat = str(raw.get("category") or "").lower()
        if cat in ("diamonds", "diamond"):
            cts = _to_dec(raw.get("totalCarats") or raw.get("carats") or 0)
            pcs = int(_to_float(raw.get("totalPieces") or raw.get("pieces") or 0))
            rate = _to_float(raw.get("ratePerCarat") or 0)
            carats += cts; pieces += pcs
            kind = " ".join(x for x in [raw.get("classification") or "", raw.get("shape") or ""] if x).strip()
            parts.append(f"{float(cts):.3f} ct{f' {kind}' if kind else ''}{f' ({pcs} pcs)' if pcs else ''} @ ₹{rate:,.0f}/ct")
        elif cat in ("bullion", "gold", "silver"):
            g = _to_dec(raw.get("weightGrams") or 0)
            rate = _to_float(raw.get("ratePerGram") or 0)
            if _is_silver_line(raw):
                if silver is not None:
                    silver.append(g)
                parts.append(f"{float(g):.3f} g {raw.get('metalType') or 'silver'} @ ₹{rate:,.2f}/g")
            else:
                grams += g
                parts.append(f"{float(g):.3f} g {raw.get('metalType') or 'gold'} @ ₹{rate:,.0f}/g")
        else:
            parts.append(f"{raw.get('title') or 'Jewellery'} {raw.get('sku') or ''} ({_to_float(raw.get('netWeightGrams')):.3f} g)".replace("  ", " "))
    return carats, pieces, grams, "; ".join(parts)


def post_purchase_to_party(receipt):
    """Show a purchase bill (and what was paid with it) in the supplier's
    khata / Full Passbook and Shop Cashbook (or Partner Khata when paid by a Partner). Safe to call twice."""
    party = party_for_supplier(receipt.supplier)
    voucher = f"PUR-{receipt.receipt_number}-{receipt.pk}"
    extra = dict(receipt.extra or {})
    entry_date = str(receipt.receipt_date or _today_str())[:10]
    entry = None

    if party and not PartyLedgerEntry.objects.filter(voucher_no=voucher).exists():
        silver_lines = []
        carats, pieces, grams, summary = _purchase_summary(receipt.items, silver=silver_lines)
        silver_grams = sum(silver_lines, Decimal("0"))
        # A silver-only bill goes on the dealer's silver balance; with gold too, gold is the weight shown.
        metal = "SILVER" if silver_grams > 0 and grams <= 0 else "GOLD"
        if metal == "SILVER":
            grams = silver_grams
        tax = _to_float(extra.get("taxAmount"))
        gst_pct = extra.get("gstPercent")
        tax_text = f" + GST{f' {gst_pct}%' if gst_pct not in (None, '') else ''} ₹{tax:,.2f}" if tax else ""
        entry = PartyLedgerEntry.objects.create(
            voucher_no=voucher,
            party=party,
            party_name=party.name,
            party_type=party.party_type,
            entry_date=entry_date,
            category="PURCHASE_BILL",
            transaction_type="CREDIT",
            amount=receipt.total_amount,
            gold_weight_grams=grams,
            metal=metal,
            diamond_carats=carats,
            diamond_pieces=pieces,
            payment_mode="Purchase Bill",
            description=f"Purchase bill {receipt.receipt_number}: {summary}{tax_text}"[:300],
            extra={"purchaseId": str(receipt.pk), "receiptNumber": receipt.receipt_number, "taxAmount": tax, "gstPercent": gst_pct,
                   "silverGrams": float(silver_grams)},
        )

    paid_voucher = f"{voucher}-PAID"
    if receipt.paid_amount and receipt.paid_amount > 0 and not PartyLedgerEntry.objects.filter(voucher_no=paid_voucher).exists():
        is_dia = "diamond" in str(receipt.category or "").lower()
        sup_name = (party.name if party else (receipt.supplier_name or "Supplier"))
        sup_type = (party.party_type if party else ("DIAMOND_SUPPLIER" if is_dia else "BULLION_SUPPLIER"))
        partner_id = str(extra.get("paidByPartner") or "").strip()
        partner_name = str(extra.get("paidByName") or "").strip()
        bank_account = "" if "cash" in str(receipt.payment_mode or "Cash").lower() else str(extra.get("bankAccount") or "").strip()
        pay_mode = receipt.payment_mode if str(receipt.payment_mode or "").lower() != "unpaid" else "Cash"
        paid_desc = f"Paid with purchase bill {receipt.receipt_number}"
        if partner_name:
            paid_desc += f" (Paid by {partner_name})"
        PartyLedgerEntry.objects.create(
            voucher_no=paid_voucher,
            party=party,
            party_name=sup_name,
            party_type=sup_type,
            entry_date=entry_date,
            category="SUPPLIER_PAYMENT",
            transaction_type="DEBIT",
            amount=receipt.paid_amount,
            payment_mode=pay_mode or "Cash",
            description=paid_desc[:300],
            extra={
                "purchaseId": str(receipt.pk),
                "receiptNumber": receipt.receipt_number,
                "bankAccount": bank_account,
                "paidByPartner": partner_id,
                "paidByName": partner_name,
            },
        )
    return entry


def _create_purchase_stock_items(receipt, items):
    cat = (receipt.category or "jewellery").lower()
    r_extra = receipt.extra or {}
    stock_purchase_meta = {
        "purchaseId": str(receipt.pk),
        **({"paidByPartner": r_extra["paidByPartner"]} if r_extra.get("paidByPartner") else {}),
        **({"paidByName": r_extra["paidByName"]} if r_extra.get("paidByName") else {}),
        **({"bankAccount": r_extra["bankAccount"]} if r_extra.get("bankAccount") else {}),
    }
    created_ids = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item_cat = (raw.get("category") or cat).lower()
        if item_cat in ("bullion", "gold", "silver"):
            is_silver = _is_silver_line({**raw, "category": item_cat})
            bar_extra = {
                **stock_purchase_meta,
                **market_discount_extra(
                    raw.get("weightGrams") or raw.get("weight_grams"),
                    raw.get("ratePerGram") or raw.get("rate_per_gram"),
                    raw.get("marketRatePerGram"),
                ),
            }
            stock = BullionStock.objects.create(
                batch_number=_free_code(BullionStock, "batch_number", raw.get("batchNumber") or raw.get("batch_number"), "Batch number") or make_code("SLV" if is_silver else "BULL"),
                barcode=raw.get("barcode") or "",
                metal="SILVER" if is_silver else "GOLD",
                metal_type=raw.get("metalType") or raw.get("metal_type") or ("999 Silver Bullion" if is_silver else "24K Gold Bullion"),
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
                # Market rate vs bill rate: plus linked purchase bill metadata.
                extra=bar_extra,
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
                lot_number=_free_code(DiamondLot, "lot_number", raw.get("lotNumber") or raw.get("lot_number"), "Lot number") or make_code("DIA"),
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
                supplier_name=receipt.supplier_name,
                voucher_number=receipt.receipt_number,
                location=raw.get("location") or "Diamond Safe",
                status="IN_STOCK",
                extra=dict(stock_purchase_meta),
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
                sku=_free_code(JewelleryStock, "sku", raw.get("sku"), "SKU") or make_code("JWL"),
                tag_number=_free_code(JewelleryStock, "tag_number", raw.get("tagNumber") or raw.get("tag_number"), "Tag") or make_code("TAG"),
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
            # Keep the rest of the item details (photo, hallmark, gold /
            # diamond rates, notes...) the same way a direct stock entry does.
            details = {k: v for k, v in raw.items() if k not in ("category", "status", "id")}
            if raw.get("jewelleryCategory"):
                details["category"] = raw["jewelleryCategory"]
            details.update(supplierName=receipt.supplier_name, voucherNumber=receipt.receipt_number)
            serializer = JewelleryStockSerializer(stock, data=details, partial=True)
            if serializer.is_valid():
                stock = serializer.save()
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
        po_lines = data.get("lines") if isinstance(data.get("lines"), list) else (data.get("items") or [])
        computed_total = sum(
            _to_float(line.get("unitRate") if line.get("unitRate") is not None else line.get("amount"), 0.0)
            * (_to_float(line.get("orderedQuantity"), 1.0) or 1.0)
            for line in po_lines
            if isinstance(line, dict)
        )
        obj = PurchaseOrder.objects.create(
            po_number=data.get("poNumber") or data.get("po_number") or make_code("PO"),
            supplier=supplier,
            supplier_name=data.get("supplierName") or data.get("supplier_name") or (supplier.name if supplier else ""),
            category=data.get("category") or "JEWELLERY",
            order_date=data.get("orderDate") or data.get("order_date") or _today_str(),
            expected_date=data.get("expectedDate") or data.get("expected_date") or "",
            total_amount=_to_dec(data.get("totalAmount") or data.get("total_amount") or computed_total),
            status=data.get("status") or "OPEN",
            items=po_lines,
            notes=data.get("notes") or "",
            extra=data.get("extra") or {},
        )
        return PurchaseOrderSerializer(obj).data

    if resource == "purchases":
        from accounting.models import PartnerTransaction
        from orders.utils import _resolve_partner_name

        supplier = _get_object_by_pk(Supplier, data.get("supplierId") or data.get("supplier_id") or "")
        if supplier:
            supplier = Supplier.objects.select_for_update().get(pk=supplier.pk)
        po = _get_object_by_pk(PurchaseOrder, data.get("purchaseOrderId") or data.get("purchase_order_id") or "")
        total_amount = _to_dec(data.get("totalAmount") or data.get("total_amount") or data.get("total") or 0)
        paid_amount = _to_dec(data.get("paidAmount") or data.get("paid_amount") or 0)
        raw_mode = str(data.get("paymentMode") or data.get("payment_mode") or "").strip()
        if paid_amount > 0:
            pay_mode = "Cash" if not raw_mode or raw_mode.lower() == "unpaid" else raw_mode
            partner_id, partner_name = _resolve_partner_name(data.get("partnerId") or data.get("paidByPartner"))
            bank_account = "" if "cash" in pay_mode.lower() else str(data.get("bankAccount") or "").strip()
        else:
            pay_mode = raw_mode or "Unpaid"
            partner_id, partner_name, bank_account = "", "", ""

        extra = dict(data.get("extra") or {})
        if data.get("supplierInvoiceNumber"):
            extra["supplierInvoiceNumber"] = data["supplierInvoiceNumber"]
        for key in ("taxAmount", "gstPercent", "subtotal"):
            if data.get(key) not in (None, ""):
                extra[key] = data[key]
        if paid_amount > 0:
            extra["paidByPartner"] = partner_id
            extra["paidByName"] = partner_name
            extra["bankAccount"] = bank_account

        raw_lines = data.get("lines") if isinstance(data.get("lines"), list) else None
        raw_items = data.get("items") if isinstance(data.get("items"), list) else None
        items_list = raw_items or [
            {"category": line.get("category"), **(line.get("item") or {})} if isinstance(line, dict) and isinstance(line.get("item"), dict) else line
            for line in (raw_lines or [])
        ]
        receipt = PurchaseReceipt.objects.create(
            receipt_number=data.get("receiptNumber") or data.get("receipt_number") or data.get("supplierInvoiceNumber") or make_code("GRN"),
            purchase_order=po,
            supplier=supplier,
            supplier_name=data.get("supplierName") or data.get("supplier_name") or (supplier.name if supplier else ""),
            category=data.get("category") or (items_list[0].get("category") if items_list and isinstance(items_list[0], dict) else "JEWELLERY"),
            receipt_date=data.get("receiptDate") or data.get("receipt_date") or data.get("date") or _today_str(),
            total_amount=total_amount,
            paid_amount=paid_amount,
            payment_mode=pay_mode,
            items=items_list,
            notes=data.get("notes") or "",
            extra=extra,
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
        if paid_amount > 0 and partner_id:
            PartnerTransaction.objects.create(
                partner_id=partner_id,
                partner_name=partner_name,
                tx_type="POCKET_EXPENSE",
                amount=paid_amount,
                tx_date=receipt.receipt_date,
                status="HELD",
                description=f"Purchase bill {receipt.receipt_number} paid to {receipt.supplier_name or 'Supplier'}"[:300],
                extra={
                    "purchaseId": str(receipt.pk),
                    "receiptNumber": receipt.receipt_number,
                    "supplierName": receipt.supplier_name,
                    "paymentMode": pay_mode,
                    "bankAccount": bank_account,
                },
            )
        post_purchase_to_party(receipt)
        return PurchaseReceiptSerializer(receipt).data

    if resource == "returns" and data.get("lineIndex") not in (None, ""):
        # A return of one bill line: credit note, refund and stock (billing/lifecycle.py).
        from billing.lifecycle import create_sales_return

        return SalesReturnSerializer(create_sales_return(data)).data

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
        fields = [
            (["qcStatus", "qc_status"], "qc_status", None),
            (["refundAmount", "refund_amount"], "refund_amount", _to_dec),
            (["restockCategory", "restock_category"], "restock_category", None),
            (["restockItemId", "restock_item_id"], "restock_item_id", str),
            (["reason"], "reason", None),
        ]
        if (obj.extra or {}).get("creditNoteNumber"):
            # An issued credit note: only its QC result can change.
            fields = fields[:1]
        _apply_updates(obj, fields, data)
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
        "insurance_policies": [
            (["policyNumber", "policy_number"], "policy_number", None),
            (["insurer"], "insurer", None),
            (["policyType", "policy_type"], "policy_type", None),
            (["sumInsured", "sum_insured"], "sum_insured", _to_dec),
            (["premiumAmount", "premium_amount"], "premium_amount", _to_dec),
            (["validFrom", "valid_from"], "valid_from", None),
            (["validTo", "valid_to"], "valid_to", None),
            (["branchOrVault", "branch_or_vault"], "branch_or_vault", None),
            (["status"], "status", None),
        ],
        "exhibition_events": [
            (["title"], "title", None), (["city"], "city", None), (["venue"], "venue", None),
            (["totalStockValue", "total_stock_value"], "total_stock_value", _to_dec),
            (["soldAmount", "sold_amount"], "sold_amount", _to_dec),
            (["expensesAmount", "expenses_amount"], "expenses_amount", _to_dec),
            (["status"], "status", None),
        ],
        "tds_entries": [
            (["sectionCode", "section_code"], "section_code", None),
            (["partyName", "party_name"], "party_name", None),
            (["partyPan", "party_pan"], "party_pan", None),
            (["grossAmount", "gross_amount"], "gross_amount", _to_dec),
            (["taxRatePct", "tax_rate_pct"], "tax_rate_pct", _to_dec),
            (["challanNumber", "challan_number"], "challan_number", None),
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


def _reverse_purchase_bill(receipt):
    extra = receipt.extra or {}
    if extra.get("debitNoteTotal"):
        raise ValueError("This purchase bill has a debit note (goods sent back), so it can't be deleted.")
    created_ids = [str(x) for x in (extra.get("createdStockIds") or []) if str(x).isdigit()]
    items = [raw for raw in (receipt.items or []) if isinstance(raw, dict)]
    cat_default = (receipt.category or "jewellery").lower()

    stock_targets = []
    for idx, stock_id in enumerate(created_ids):
        raw = items[idx] if idx < len(items) else {}
        item_cat = (raw.get("category") or cat_default).lower()
        if item_cat in ("bullion", "gold", "silver"):
            bar = BullionStock.objects.active().select_for_update().filter(pk=int(stock_id)).first()
            if bar is None:
                raise ValueError("Stock from this purchase bill has already been removed or modified.")
            orig_wt = _to_dec(raw.get("weightGrams") or raw.get("weight_grams") or 0)
            if bar.status != "IN_STOCK" or (orig_wt > 0 and Decimal(str(bar.weight_grams or 0)) < orig_wt):
                raise ValueError(f"Bullion batch {bar.batch_number} from this bill has already been issued or used.")
            stock_targets.append(("bullion", bar))
        elif item_cat in ("diamonds", "diamond"):
            lot = DiamondLot.objects.active().select_for_update().filter(pk=int(stock_id)).first()
            if lot is None:
                raise ValueError("Diamond lot from this purchase bill has already been removed.")
            if lot.status == "EXHAUSTED" or Decimal(str(lot.available_carats or 0)) < Decimal(str(lot.total_carats or 0)):
                raise ValueError(f"Diamond lot {lot.lot_number} from this bill has already been issued or used.")
            stock_targets.append(("diamonds", lot))
        else:
            piece = JewelleryStock.objects.active().select_for_update().filter(pk=int(stock_id)).first()
            if piece is None or piece.status in ("SOLD", "DELIVERED", "IN_TRANSIT", "ON_APPROVAL"):
                raise ValueError("A finished piece from this purchase bill is already sold, transferred, or on approval.")
            stock_targets.append(("jewellery", piece))

    for kind, stock_obj in stock_targets:
        stock_obj.is_active = False
        stock_obj.save(update_fields=["is_active", "updated_at"])
        StockMovement.objects.create(
            category=kind,
            item_id=str(stock_obj.pk),
            sku_or_lot=getattr(stock_obj, "batch_number", None) or getattr(stock_obj, "lot_number", None) or getattr(stock_obj, "sku", ""),
            movement_type="PURCHASE_DELETED",
            weight_delta=-Decimal(str(getattr(stock_obj, "weight_grams", None) or getattr(stock_obj, "net_weight_grams", 0) or 0)),
            carats_delta=-Decimal(str(getattr(stock_obj, "available_carats", None) or getattr(stock_obj, "diamond_carats", 0) or 0)),
            reference_number=receipt.receipt_number,
            note=f"Purchase bill {receipt.receipt_number} deleted",
        )

    unpaid = max(Decimal("0.00"), Decimal(str(receipt.total_amount or 0)) - Decimal(str(receipt.paid_amount or 0)))
    if receipt.supplier_id and unpaid > 0:
        sup = Supplier.objects.active().select_for_update().filter(pk=receipt.supplier_id).first()
        if sup:
            sup.balance_due = max(Decimal("0.00"), Decimal(str(sup.balance_due or 0)) - unpaid)
            sup.save(update_fields=["balance_due", "updated_at"])

    PartyLedgerEntry.objects.active().filter(
        Q(extra__purchaseId=str(receipt.pk)) | Q(voucher_no__in=[f"PUR-{receipt.receipt_number}-{receipt.pk}", f"PUR-{receipt.receipt_number}-{receipt.pk}-PAID"])
    ).update(is_active=False)
    from accounting.models import PartnerTransaction
    PartnerTransaction.objects.active().filter(extra__purchaseId=str(receipt.pk)).update(is_active=False)

    if receipt.purchase_order_id:
        po = PurchaseOrder.objects.active().filter(pk=receipt.purchase_order_id).first()
        if po and not PurchaseReceipt.objects.active().filter(purchase_order=po).exclude(pk=receipt.pk).exists():
            po.status = "OPEN"
            po.save(update_fields=["status", "updated_at"])


@transaction.atomic
def delete_operations_resource(resource, pk):
    model, _ = RESOURCE_REGISTRY[resource]
    obj = _get_object_by_pk(model, pk)
    if not obj:
        return False
    if resource == "returns" and (obj.extra or {}).get("creditNoteNumber"):
        # Its refund, stock move and GST credit note are already booked.
        raise ValueError("A credit note can't be deleted once issued.")
    if resource == "purchases":
        _reverse_purchase_bill(obj)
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
    from accounting.models import PartnerTransaction
    from orders.utils import _resolve_partner_name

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
    payment_date = data.get("paymentDate") or data.get("payment_date") or data.get("date") or _today_str()
    payment_mode = data.get("paymentMode") or data.get("payment_mode") or "Bank Transfer"
    is_cash = "cash" in str(payment_mode).lower()
    partner_id, partner_name = _resolve_partner_name(data.get("partnerId") or data.get("paidByPartner"))
    bank_account = "" if is_cash else str(data.get("bankAccount") or "").strip()

    purchase_id = str(data.get("purchaseId") or data.get("purchase_id") or "")
    purchase = PurchaseReceipt.objects.active().select_for_update().filter(
        pk=int(purchase_id), supplier=supplier).first() if purchase_id.isdigit() else None

    pay_extra = {
        "purchaseId": str(purchase.pk) if purchase else purchase_id,
        "receiptNumber": purchase.receipt_number if purchase else "",
        "paidByPartner": partner_id,
        "paidByName": partner_name,
        "bankAccount": bank_account,
    }
    payment = SupplierPayment.objects.create(
        voucher_no=voucher_no,
        supplier=supplier,
        supplier_name=supplier.name,
        amount=amount,
        payment_date=payment_date,
        payment_mode=payment_mode,
        reference_number=data.get("reference") or data.get("referenceNumber") or data.get("reference_number") or "",
        notes=data.get("notes") or "",
        extra=pay_extra,
    )

    supplier.balance_due = max(Decimal("0.00"), supplier.balance_due - amount)
    supplier.save(update_fields=["balance_due", "updated_at"])

    # Paid against one purchase bill: that bill's due goes down too.
    if purchase is not None:
        purchase.paid_amount = _to_dec(purchase.paid_amount) + amount
        purchase.save(update_fields=["paid_amount", "updated_at"])

    if partner_id:
        PartnerTransaction.objects.create(
            partner_id=partner_id,
            partner_name=partner_name,
            tx_type="POCKET_EXPENSE",
            amount=amount,
            tx_date=payment_date,
            status="HELD",
            description=(
                f"Supplier payment {voucher_no} to {supplier.name}"
                + (f" ({purchase.receipt_number})" if purchase else "")
            )[:300],
            extra={
                "supplierPaymentId": str(payment.pk),
                "purchaseId": str(purchase.pk) if purchase else purchase_id,
                "supplierName": supplier.name,
                "paymentMode": payment_mode,
                "bankAccount": bank_account,
            },
        )

    party = party_for_supplier(supplier)
    is_dia = str(supplier.supplier_type or "").upper() == "DIAMOND"
    desc = f"Supplier payment {voucher_no} to {supplier.name}"
    if partner_name:
        desc += f" (Paid by {partner_name})"
    PartyLedgerEntry.objects.create(
        voucher_no=voucher_no,
        party=party,
        party_name=party.name if party else supplier.name,
        party_type=party.party_type if party else ("DIAMOND_SUPPLIER" if is_dia else "BULLION_SUPPLIER"),
        entry_date=payment_date,
        category="SUPPLIER_PAYMENT",
        transaction_type="DEBIT",
        amount=amount,
        payment_mode=payment_mode,
        description=desc[:300],
        notes=data.get("notes") or "",
        extra=pay_extra,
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
    from core.services.settings import get_settings_data
    invoice = _find_invoice(invoice_id)
    if not invoice:
        return None
    existing = EInvoiceRecord.objects.active().filter(invoice=invoice).first()
    settings_data = get_settings_data()
    company = settings_data.get("company") or {}
    jewellery_hsn = str((settings_data.get("tax") or {}).get("hsnCode") or "")
    seller_state = str(company.get("stateCode") or "24").strip() or "24"
    meta = dict(invoice.metadata or {})
    raw_pos = str(meta.get("placeOfSupply") or "").strip()
    pos_code = raw_pos[:2] if len(raw_pos) >= 2 and raw_pos[:2].isdigit() else seller_state
    buyer_gstin = (invoice.customer_gstin or "").strip().upper()
    if len(buyer_gstin) >= 2 and buyer_gstin[:2].isdigit() and not raw_pos:
        pos_code = buyer_gstin[:2]
    inter_state = str(meta.get("supplyType") or "").upper() == "INTER_STATE" or (pos_code != seller_state)
    gst_amt = float(invoice.gst_amount or 0)
    gst_rate = float(invoice.gst_rate) if invoice.gst_rate is not None else 3.0
    taxable = float(invoice.taxable_amount or 0)
    total = float(invoice.total_amount or 0)
    if inter_state:
        cgst_val, sgst_val, igst_val = 0.0, 0.0, round(gst_amt, 2)
    else:
        cgst_val = round(gst_amt / 2, 2)
        sgst_val = round(gst_amt - cgst_val, 2)
        igst_val = 0.0
    nic_payload = {
        "Version": "1.1",
        "TranDtls": {"TaxSch": "GST", "SupTyp": "B2B" if buyer_gstin else "B2C"},
        "DocDtls": {"Typ": "INV", "No": invoice.invoice_number, "Dt": invoice.invoice_date},
        "SellerDtls": {
            "Gstin": company.get("gstin") or "",
            "LglNm": company.get("legalName") or "",
            "Addr1": company.get("address") or "",
            "Loc": company.get("city") or "",
            "Pin": int(company["postalCode"]) if str(company.get("postalCode", "")).isdigit() else 395003,
            "Stcd": seller_state,
        },
        "BuyerDtls": {
            "Gstin": buyer_gstin or "URP",
            "LglNm": invoice.customer_name or "Walk-in Client",
            "Pos": pos_code,
        },
        "ItemList": [
            {
                "SlNo": str(idx),
                "PrdDesc": it.get("title") or it.get("description") or it.get("category") or "Fine Jewellery",
                "HsnCd": str(it.get("hsn") or it.get("hsnCode") or jewellery_hsn),
                "Qty": float(it.get("netWeightGrams") or it.get("grossWeightGrams") or 1),
                "Unit": "GMS",
                "TotAmt": float(it.get("totalAmount") or it.get("amount") or taxable),
                "GstRt": gst_rate,
            }
            for idx, it in enumerate((invoice.items or []), start=1)
        ],
        "ValDtls": {
            "AssVal": round(taxable, 2),
            "CgstVal": cgst_val,
            "SgstVal": sgst_val,
            "IgstVal": igst_val,
            "TotInvVal": round(total, 2),
        },
    }
    return {
        "invoiceId": str(invoice.pk),
        "invoiceNumber": invoice.invoice_number,
        "invoiceDate": invoice.invoice_date,
        "customerName": invoice.customer_name,
        "customerGstin": invoice.customer_gstin,
        "taxableAmount": taxable,
        "gstAmount": gst_amt,
        "totalAmount": total,
        "items": invoice.items,
        "registered": bool(existing),
        "einvoice": EInvoiceRecordSerializer(existing).data if existing else None,
        "nicPayload": nic_payload,
    }


@transaction.atomic
def register_einvoice(invoice_id, payload):
    from core.services.settings import get_settings_data
    invoice = _find_invoice(invoice_id)
    if not invoice:
        return None
    data = dict(payload or {})
    existing = EInvoiceRecord.objects.active().filter(invoice=invoice).first()
    if existing and existing.irn and not data.get("allowReplace"):
        raise ValueError(f"E-Invoice is already registered (IRN: {existing.irn}).")

    manual_irn = str(data.get("irn") or "").strip()
    if not manual_irn:
        if float(invoice.gst_amount or 0) <= 0:
            raise ValueError("E-Invoice applies only to GST invoices with tax charged (not 0% GST or non-GST memos).")
        if not str(invoice.customer_gstin or "").strip():
            raise ValueError("Add the buyer's GSTIN before registering a B2B e-invoice (B2C retail bills do not need an IRN).")

    integrations = get_settings_data().get("integrations") or {}
    gsp_url = (integrations.get("gspApiUrl") or "").strip()
    gsp_client = (integrations.get("gspClientId") or "").strip()

    live_response = None
    if not manual_irn:
        if not (gsp_url and gsp_client):
            raise ValueError("GSP API credentials are not configured. Set them in Settings → Integrations or enter an official IRN manually.")
        import requests
        preview = preview_einvoice(invoice_id) or {}
        headers = {"client_id": gsp_client}
        if integrations.get("gspClientSecret"):
            headers["client_secret"] = integrations.get("gspClientSecret")
        try:
            resp = requests.post(gsp_url, json=preview.get("nicPayload", {}), headers=headers, timeout=10)
            resp.raise_for_status()
            live_response = resp.json() if resp.content else {}
        except Exception as exc:
            raise ValueError(f"Could not register e-invoice with GSP: {exc}") from exc
        if not (live_response or {}).get("Irn"):
            raise ValueError("GSP response did not include an IRN.")

    irn = manual_irn or str(live_response.get("Irn")).strip()
    ack_no = str(data.get("ackNo") or data.get("ack_no") or (live_response or {}).get("AckNo") or "")
    ack_date = str(data.get("ackDate") or data.get("ack_date") or (live_response or {}).get("AckDt") or now_iso())
    source = "GSP_LIVE" if live_response else "MANUAL"

    record, _ = EInvoiceRecord.objects.update_or_create(
        invoice=invoice,
        defaults={
            "invoice_number": invoice.invoice_number,
            "irn": irn,
            "ack_no": ack_no,
            "ack_date": ack_date,
            "status": "REGISTERED",
            "payload": {**data, **({"gspResponse": live_response} if live_response else {})},
            "is_active": True,
        },
    )
    meta = dict(invoice.metadata or {})
    meta["einvoice"] = {
        "irn": irn,
        "ackNo": ack_no,
        "ackDate": ack_date,
        "status": "REGISTERED",
        "source": source,
    }
    invoice.metadata = meta
    invoice.save(update_fields=["metadata", "updated_at"])
    return EInvoiceRecordSerializer(record).data


def parse_bank_statement_csv_rows(csv_text):
    import csv
    import io
    raw = str(csv_text or "").strip()
    if not raw:
        raise ValueError("CSV statement content is empty.")
    reader = csv.DictReader(io.StringIO(raw))
    parsed = []
    for row in reader:
        norm = {str(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        dt = norm.get("date") or norm.get("txn date") or norm.get("statement date") or _today_str()
        ref = norm.get("reference") or norm.get("ref") or norm.get("utr") or norm.get("chq/ref no") or ""
        desc = norm.get("description") or norm.get("narration") or norm.get("particulars") or "Bank entry"
        amt = _to_dec(norm.get("amount") or 0)
        debit = _to_dec(norm.get("debit") or norm.get("withdrawal") or (abs(amt) if amt < 0 else 0))
        credit = _to_dec(norm.get("credit") or norm.get("deposit") or (amt if amt > 0 else 0))
        if debit == 0 and credit == 0:
            continue
        parsed.append({
            "statement_date": dt[:20],
            "reference": ref[:120],
            "description": desc[:300],
            "debit": debit,
            "credit": credit,
        })
    return parsed


@transaction.atomic
def import_bank_statement_csv(csv_text, bank_account="Primary Current Account"):
    created = []
    for row in parse_bank_statement_csv_rows(csv_text):
        line = BankStatementLine.objects.create(
            statement_date=row["statement_date"],
            bank_account=bank_account,
            reference=row["reference"],
            description=row["description"],
            debit=row["debit"],
            credit=row["credit"],
        )
        created.append(line)
    return {"importedCount": len(created), "lines": BankStatementLineSerializer(created, many=True).data}


@transaction.atomic
def auto_match_bank_lines():
    from accounting.services.rozmel import NON_CASH_CATEGORIES

    active_lines = list(BankStatementLine.objects.active().order_by("statement_date", "id"))
    used = {(l.matched_source_kind, str(l.matched_source_id)) for l in active_lines if l.matched}
    unmatched = [l for l in active_lines if not l.matched]
    invoices = list(TaxInvoice.objects.active())
    expenses = list(Expense.objects.active())
    ledgers = [
        e for e in PartyLedgerEntry.objects.active()
        if (e.category or "") not in NON_CASH_CATEGORIES and "cash" not in str(e.payment_mode or "").lower()
    ]
    matched_count = 0

    def _close_amt(a, b):
        return abs(Decimal(str(a or 0)) - Decimal(str(b or 0))) <= Decimal("1.00")

    def _bind(line, kind, src):
        nonlocal matched_count
        line.matched = True
        line.matched_source_kind = kind
        line.matched_source_id = str(src.pk)
        line.save(update_fields=["matched", "matched_source_kind", "matched_source_id", "updated_at"])
        used.add((kind, str(src.pk)))
        matched_count += 1

    # Pass 1: exact reference match; Pass 2: amount-based fallback.
    for strict_ref in (True, False):
        for line in unmatched:
            if line.matched:
                continue
            ref = (line.reference or "").strip().lower()
            if strict_ref and not ref:
                continue
            if line.credit > 0:
                match_inv = next(
                    (
                        i for i in invoices
                        if ("INVOICE", str(i.pk)) not in used and (
                            (ref and ref in (i.invoice_number or "").lower())
                            or (not strict_ref and (_close_amt(i.paid_amount, line.credit) or _close_amt(i.total_amount, line.credit)))
                        )
                    ),
                    None,
                )
                if match_inv:
                    _bind(line, "INVOICE", match_inv)
                    continue
                match_led = next(
                    (
                        e for e in ledgers
                        if e.transaction_type == "CREDIT" and ("LEDGER", str(e.pk)) not in used and (
                            (ref and ref in (e.voucher_no or "").lower())
                            or (not strict_ref and _close_amt(e.amount, line.credit))
                        )
                    ),
                    None,
                )
                if match_led:
                    _bind(line, "LEDGER", match_led)
            elif line.debit > 0:
                match_exp = None if strict_ref else next(
                    (
                        e for e in expenses
                        if ("EXPENSE", str(e.pk)) not in used
                        and "cash" not in str(e.payment_mode or "").lower()
                        and _close_amt(e.amount, line.debit)
                    ),
                    None,
                )
                if match_exp:
                    _bind(line, "EXPENSE", match_exp)
                    continue
                match_led = next(
                    (
                        e for e in ledgers
                        if e.transaction_type == "DEBIT" and ("LEDGER", str(e.pk)) not in used and (
                            (ref and ref in (e.voucher_no or "").lower())
                            or (not strict_ref and _close_amt(e.amount, line.debit))
                        )
                    ),
                    None,
                )
                if match_led:
                    _bind(line, "LEDGER", match_led)
    return {"matchedCount": matched_count, "remainingUnmatched": BankStatementLine.objects.active().filter(matched=False).count()}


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
        trial_balance.append({
            **row,
            "type": row["accountType"],
            "balance": net,
            "netBalance": net,
        })

    unmatched_lines = BankStatementLineSerializer([b for b in bank_lines if not b.matched], many=True).data
    posted_map = {
        (row.source_kind, row.source_id): row.journal_entry.entry_number
        for row in PostedFinanceSource.objects.select_related("journal_entry").all()
    }

    linked_activity = []
    for inv in TaxInvoice.objects.active().order_by("-id")[:25]:
        j_ref = posted_map.get(("invoice", str(inv.pk)), "")
        linked_activity.append({
            "kind": "invoice",
            "sourceType": "INVOICE",
            "id": str(inv.pk),
            "sourceId": str(inv.pk),
            "reference": inv.invoice_number,
            "date": inv.invoice_date,
            "party": inv.customer_name,
            "amount": float(inv.total_amount),
            "description": f"Sales invoice for {inv.customer_name}",
            "posted": bool(j_ref),
            "journalReference": j_ref,
        })
    for pur in PurchaseReceipt.objects.active().order_by("-id")[:25]:
        j_ref = posted_map.get(("purchase", str(pur.pk)), "")
        linked_activity.append({
            "kind": "purchase",
            "sourceType": "PURCHASE",
            "id": str(pur.pk),
            "sourceId": str(pur.pk),
            "reference": pur.receipt_number,
            "date": pur.receipt_date,
            "party": pur.supplier_name,
            "amount": float(pur.total_amount),
            "description": f"Purchase receipt from {pur.supplier_name}",
            "posted": bool(j_ref),
            "journalReference": j_ref,
        })
    for exp in Expense.objects.active().order_by("-id")[:25]:
        j_ref = posted_map.get(("expense", str(exp.pk)), "")
        linked_activity.append({
            "kind": "expense",
            "sourceType": "EXPENSE",
            "id": str(exp.pk),
            "sourceId": str(exp.pk),
            "reference": exp.title,
            "date": str(exp.expense_date),
            "party": exp.paid_to or exp.category,
            "amount": float(exp.amount),
            "description": f"{exp.category}: {exp.paid_to}",
            "posted": bool(j_ref),
            "journalReference": j_ref,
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
