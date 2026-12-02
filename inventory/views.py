from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView
from inventory.models import BullionStock, DiamondLot, JewelleryStock
from inventory.serializers import BullionStockSerializer, DiamondLotSerializer, JewelleryStockSerializer
from inventory.services import (
    active_session, available_resources, clear_inventory,
    finish_inventory_count, inventory_overview, scan_inventory_item,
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

    def get_serializer_class(self):
        return self._pair()[1]

    def get_queryset(self):
        model, _ = self._pair()
        return model.objects.active()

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
