from rest_framework import serializers
from inventory.models import BullionStock, DiamondLot, InventoryCountSession, JewelleryStock


class _ExtraMixin:
    def _split_extra(self, data, known_fields):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        raw.pop("category", None) if "category" not in known_fields else None
        extra = {k: v for k, v in raw.items() if k not in known_fields}
        clean = {k: v for k, v in raw.items() if k in known_fields}
        return clean, extra

    def _merge_extra(self, instance, representation):
        merged = {**(instance.extra or {}), **representation}
        merged["id"] = str(instance.pk)
        return merged


class JewelleryStockSerializer(_ExtraMixin, serializers.ModelSerializer):
    tagNumber = serializers.CharField(source="tag_number", required=False, allow_blank=True)
    goldPurity = serializers.CharField(source="gold_purity", required=False, allow_blank=True)
    grossWeightGrams = serializers.DecimalField(source="gross_weight_grams", max_digits=10, decimal_places=3, required=False)
    netWeightGrams = serializers.DecimalField(source="net_weight_grams", max_digits=10, decimal_places=3, required=False)
    diamondCarats = serializers.DecimalField(source="diamond_carats", max_digits=10, decimal_places=3, required=False)
    diamondPieces = serializers.IntegerField(source="diamond_pieces", required=False)
    costPrice = serializers.DecimalField(source="cost_price", max_digits=14, decimal_places=2, required=False)
    sellingPrice = serializers.DecimalField(source="selling_price", max_digits=14, decimal_places=2, required=False)
    hallmarkNumber = serializers.CharField(source="hallmark_number", required=False, allow_blank=True)
    pendingTransferId = serializers.CharField(source="pending_transfer_id", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = JewelleryStock
        fields = [
            "id", "sku", "tagNumber", "barcode", "title", "category", "goldPurity",
            "grossWeightGrams", "netWeightGrams", "diamondCarats", "diamondPieces",
            "costPrice", "sellingPrice", "hallmarkNumber", "huid", "location",
            "status", "pendingTransferId", "createdAt",
        ]

    def to_internal_value(self, data):
        known = set(self.Meta.fields) - {"id", "createdAt"}
        clean, extra = self._split_extra(data, known)
        validated = super().to_internal_value(clean)
        if extra:
            validated["extra"] = extra
        return validated

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("grossWeightGrams", "netWeightGrams", "diamondCarats", "costPrice", "sellingPrice"):
            data[k] = float(data[k] or 0)
        return self._merge_extra(instance, data)


class BullionStockSerializer(_ExtraMixin, serializers.ModelSerializer):
    batchNumber = serializers.CharField(source="batch_number", required=False, allow_blank=True)
    metalType = serializers.CharField(source="metal_type", required=False, allow_blank=True)
    purityPercentage = serializers.DecimalField(source="purity_percentage", max_digits=6, decimal_places=2, required=False)
    weightGrams = serializers.DecimalField(source="weight_grams", max_digits=10, decimal_places=3, required=False)
    fineWeightGrams = serializers.DecimalField(source="fine_weight_grams", max_digits=10, decimal_places=3, required=False)
    ratePerGram = serializers.DecimalField(source="rate_per_gram", max_digits=14, decimal_places=2, required=False)
    totalPurchaseCost = serializers.DecimalField(source="total_purchase_cost", max_digits=14, decimal_places=2, required=False)
    entryType = serializers.CharField(source="entry_type", required=False, allow_blank=True)
    supplierName = serializers.CharField(source="supplier_name", required=False, allow_blank=True)
    voucherNumber = serializers.CharField(source="voucher_number", required=False, allow_blank=True)
    pendingTransferId = serializers.CharField(source="pending_transfer_id", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = BullionStock
        fields = [
            "id", "batchNumber", "barcode", "metalType", "purityPercentage",
            "weightGrams", "fineWeightGrams", "ratePerGram", "totalPurchaseCost",
            "entryType", "supplierName", "voucherNumber", "location",
            "status", "pendingTransferId", "createdAt",
        ]

    def to_internal_value(self, data):
        known = set(self.Meta.fields) - {"id", "createdAt"}
        clean, extra = self._split_extra(data, known)
        validated = super().to_internal_value(clean)
        if extra:
            validated["extra"] = extra
        return validated

    def create(self, validated_data):
        if "weight_grams" in validated_data and "fine_weight_grams" not in validated_data:
            validated_data["fine_weight_grams"] = validated_data["weight_grams"]
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("purityPercentage", "weightGrams", "fineWeightGrams", "ratePerGram", "totalPurchaseCost"):
            data[k] = float(data[k] or 0)
        return self._merge_extra(instance, data)


class DiamondLotSerializer(_ExtraMixin, serializers.ModelSerializer):
    lotNumber = serializers.CharField(source="lot_number", required=False, allow_blank=True)
    sieveSize = serializers.CharField(source="sieve_size", required=False, allow_blank=True)
    totalCarats = serializers.DecimalField(source="total_carats", max_digits=10, decimal_places=3, required=False)
    availableCarats = serializers.DecimalField(source="available_carats", max_digits=10, decimal_places=3, required=False)
    pieces = serializers.IntegerField(source="total_pieces", required=False)
    availablePieces = serializers.IntegerField(source="available_pieces", required=False)
    ratePerCarat = serializers.DecimalField(source="rate_per_carat", max_digits=14, decimal_places=2, required=False)
    pendingTransferId = serializers.CharField(source="pending_transfer_id", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = DiamondLot
        fields = [
            "id", "lotNumber", "barcode", "classification", "shape", "color",
            "clarity", "sieveSize", "totalCarats", "availableCarats",
            "pieces", "availablePieces", "ratePerCarat", "location",
            "status", "pendingTransferId", "createdAt",
        ]

    def to_internal_value(self, data):
        known = set(self.Meta.fields) - {"id", "createdAt"}
        clean, extra = self._split_extra(data, known)
        validated = super().to_internal_value(clean)
        if extra:
            validated["extra"] = extra
        return validated

    def create(self, validated_data):
        if "total_carats" in validated_data and "available_carats" not in validated_data:
            validated_data["available_carats"] = validated_data["total_carats"]
        if "total_pieces" in validated_data and "available_pieces" not in validated_data:
            validated_data["available_pieces"] = validated_data["total_pieces"]
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("totalCarats", "availableCarats", "ratePerCarat"):
            data[k] = float(data[k] or 0)
        return self._merge_extra(instance, data)


class InventoryCountSessionSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source="session_code", read_only=True)
    countedItems = serializers.JSONField(source="counted_items", read_only=True)
    startedAt = serializers.DateTimeField(source="started_at", read_only=True)
    finishedAt = serializers.DateTimeField(source="finished_at", read_only=True)

    class Meta:
        model = InventoryCountSession
        fields = ["id", "status", "startedAt", "finishedAt", "countedItems", "scans"]
