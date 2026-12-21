from django.db.models import Q
from rest_framework.exceptions import NotFound
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from core.uploads import IMAGE, PDF, save_upload
from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView
from inventory.models import BullionStock, DiamondCertificate, DiamondLot, JewelleryStock, StoneAssortmentLog
from inventory.serializers import (
    BullionStockSerializer, DiamondCertificateSerializer, DiamondLotSerializer,
    JewelleryStockSerializer, StoneAssortmentLogSerializer,
)
from inventory.services import (
    active_session, assort_diamond_packets, available_resources, bulk_scan_inventory_items,
    clear_inventory, finish_inventory_count, inventory_overview, scan_inventory_item,
    serialize_session, start_inventory_count,
)

CATEGORY_MAP = {
    "jewellery": (JewelleryStock, JewelleryStockSerializer),
    "bullion": (BullionStock, BullionStockSerializer),
    "diamonds": (DiamondLot, DiamondLotSerializer),
}


class InventoryStockView(ERPListCreateAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"
    category = "jewellery"

    def _pair(self):
        return CATEGORY_MAP[self.category]

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if self.category in ("diamonds", "bullion"):
            from operations.models import PurchaseReceipt
            from operations.purchase_returns import purchase_due

            by_id = {}
            by_voucher = {}
            for pur in PurchaseReceipt.objects.active().only(
                "id", "receipt_number", "receipt_date", "supplier_id", "supplier_name",
                "total_amount", "paid_amount", "payment_mode", "extra",
            ):
                pextra = pur.extra or {}
                info = {
                    "purchaseId": str(pur.pk),
                    "supplierId": str(pur.supplier_id) if pur.supplier_id else "",
                    "purchaseNumber": pur.receipt_number or "",
                    "supplierInvoiceNumber": pextra.get("supplierInvoiceNumber") or pur.receipt_number or "",
                    "purchaseDate": pur.receipt_date or "",
                    "purchaseTotal": float(pur.total_amount or 0),
                    "purchasePaid": float(pur.paid_amount or 0),
                    "purchaseDue": float(purchase_due(pur)),
                    "purchasePaymentMode": pur.payment_mode or "Unpaid",
                    "purchaseBankAccount": pextra.get("bankAccount") or "",
                    "purchasePaidByName": pextra.get("paidByName") or "",
                    "purchasePaidByPartner": pextra.get("paidByPartner") or "",
                }
                by_id[str(pur.pk)] = info
                if pur.receipt_number:
                    by_voucher[str(pur.receipt_number).strip().upper()] = info
            ctx["purchase_lookup"] = {"by_id": by_id, "by_voucher": by_voucher}
        return ctx

    def get_serializer_class(self):
        return self._pair()[1]

    def get_queryset(self):
        model, _ = self._pair()
        qs = model.objects.active()
        branch = (self.request.query_params.get("branch") or "").strip()
        if branch and branch.upper() != "ALL":
            qs = qs.filter(Q(location__icontains=branch) | Q(extra__branchName__icontains=branch) | Q(extra__branchId=branch))
        return qs

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = serializer.save()
        return self.respond(self.get_serializer(item).data, "Stock item created", 201)


class InventoryStockDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"
    category = "jewellery"

    def _pair(self):
        return CATEGORY_MAP[self.category]

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        if self.category in ("diamonds", "bullion"):
            from operations.models import PurchaseReceipt
            from operations.purchase_returns import purchase_due

            by_id = {}
            by_voucher = {}
            for pur in PurchaseReceipt.objects.active().only(
                "id", "receipt_number", "receipt_date", "supplier_id", "supplier_name",
                "total_amount", "paid_amount", "payment_mode", "extra",
            ):
                pextra = pur.extra or {}
                info = {
                    "purchaseId": str(pur.pk),
                    "supplierId": str(pur.supplier_id) if pur.supplier_id else "",
                    "purchaseNumber": pur.receipt_number or "",
                    "supplierInvoiceNumber": pextra.get("supplierInvoiceNumber") or pur.receipt_number or "",
                    "purchaseDate": pur.receipt_date or "",
                    "purchaseTotal": float(pur.total_amount or 0),
                    "purchasePaid": float(pur.paid_amount or 0),
                    "purchaseDue": float(purchase_due(pur)),
                    "purchasePaymentMode": pur.payment_mode or "Unpaid",
                    "purchaseBankAccount": pextra.get("bankAccount") or "",
                    "purchasePaidByName": pextra.get("paidByName") or "",
                    "purchasePaidByPartner": pextra.get("paidByPartner") or "",
                }
                by_id[str(pur.pk)] = info
                if pur.receipt_number:
                    by_voucher[str(pur.receipt_number).strip().upper()] = info
            ctx["purchase_lookup"] = {"by_id": by_id, "by_voucher": by_voucher}
        return ctx

    def get_serializer_class(self):
        return self._pair()[1]

    def get_queryset(self):
        return self._pair()[0].objects.active()

    def get_object(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        qs = self.get_queryset()
        obj = qs.filter(pk=int(lookup)).first() if lookup.isdigit() else None
        if not obj:
            raise NotFound("Stock item not found.")
        return obj

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Stock item updated")

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])

    def destroy(self, request, *args, **kwargs):
        self.perform_destroy(self.get_object())
        return self.respond(message="Stock item deleted")


class InventoryStatusView(InventoryStockDetailView):
    """Status route shares the partial update behavior."""


class InventoryOverviewView(ERPAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def get(self, request):
        return self.respond(inventory_overview())


class InventoryAsOfView(ERPAPIView):
    """GET /v1/inventory/as-of?date=YYYY-MM-DD: stock as it stood at the end of a past day."""
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def get(self, request):
        from reports.services.as_of import inventory_as_of, parse_day

        day = parse_day(request.query_params.get("date"))
        if day is None:
            return self.error("Choose a past date.", status=400)
        return self.respond(inventory_as_of(day))


class AvailableResourcesView(ERPAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def get(self, request):
        return self.respond(available_resources())


class InventoryCountView(ERPAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def get(self, request):
        session = active_session()
        return self.respond(serialize_session(session))

    def post(self, request):
        return self.respond(start_inventory_count(), status=201)


class InventoryScanView(ERPAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def post(self, request, pk):
        code = str(request.data.get("code") or "").strip()
        if not code:
            return self.error("Scan or enter a barcode, SKU, tag, batch, or lot number.")
        data, error = scan_inventory_item(pk, code)
        if error:
            return self.error(error, 404 if error.startswith(("No vault", "Start")) else 409)
        return self.respond(data)


class InventoryFinishView(ERPAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def post(self, request, pk):
        session = finish_inventory_count(pk)
        return self.respond(session, "Stocktake completed") if session else self.error("Start a new stocktake before finishing.", 404)


class ClearInventoryView(ERPAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def delete(self, request):
        clear_inventory()
        return self.respond(message="Inventory cleared")


class InventoryBulkScanView(ERPAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def post(self, request, pk):
        codes = request.data.get("codes") or []
        if isinstance(codes, str):
            codes = [line.strip() for line in codes.replace(",", "\n").splitlines() if line.strip()]
        if not codes:
            return self.error("Provide one or more RFID/barcode codes to scan.", 400)
        return self.respond(bulk_scan_inventory_items(pk, codes))


class DiamondCertificateView(ERPListCreateAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"
    serializer_class = DiamondCertificateSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        return DiamondCertificate.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        raw = dict(request.data.items()) if hasattr(request.data, "items") else dict(request.data)
        upload = request.FILES.get("certFile")
        if upload:
            raw["certUrl"] = save_upload(upload, "erp/certificates", {IMAGE, PDF}, field="certFile")
        serializer = self.get_serializer(data=raw)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        return self.respond(self.get_serializer(obj).data, "Diamond certificate registered.", 201)


class DiamondCertificateDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"
    serializer_class = DiamondCertificateSerializer

    def get_queryset(self):
        return DiamondCertificate.objects.active()

    def get_object(self):
        lookup = str(self.kwargs.get("pk") or "")
        obj = self.get_queryset().filter(pk=int(lookup)).first() if lookup.isdigit() else None
        if not obj:
            raise NotFound("Certificate not found.")
        return obj

    def update(self, request, *args, **kwargs):
        obj = self.get_object()
        serializer = self.get_serializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Certificate updated.")

    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        obj.is_active = False
        obj.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Certificate deleted.")


class StoneAssortmentView(ERPListCreateAPIView):
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"
    serializer_class = StoneAssortmentLogSerializer

    def get_queryset(self):
        return StoneAssortmentLog.objects.active().select_related("source_lot", "target_lot")

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        try:
            row = assort_diamond_packets(request.data)
        except ValueError as exc:
            return self.error(str(exc), 400)
        return self.respond(row, "Diamond parcel assorted cleanly.", 201)


class RefineScrapView(ERPAPIView):
    """POST /v1/inventory/bullion/<id>/refine - turn a scrap batch into usable gold."""
    erp_module = "inventory"
    erp_permission_key = "INVENTORY"

    def post(self, request, pk):
        from django.db import transaction

        from inventory.serializers import BullionStockSerializer
        from inventory.services import StockRuleError, refine_scrap

        data = request.data
        try:
            with transaction.atomic():
                refined, loss = refine_scrap(pk, data.get("refinedWeightGrams"), data.get("refinedPurityPercentage"),
                                             note=data.get("notes") or "")
        except StockRuleError as exc:
            return self.error(str(exc), 400)
        return self.respond(BullionStockSerializer(refined).data,
                            f"Refined into {refined.batch_number}; refining loss {loss} g fine gold.", 201)
