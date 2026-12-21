from rest_framework import serializers
from inventory.models import BullionStock, DiamondLot, InventoryCountSession, JewelleryStock


def _refuse_duplicate(serializer, model, field, value, label):
    """Two active stock items may not share a tag / SKU / batch / lot number."""
    value = str(value or "").strip()
    if not value:
        return
    qs = model.objects.active().filter(**{f"{field}__iexact": value})
    if serializer.instance is not None:
        qs = qs.exclude(pk=serializer.instance.pk)
    if qs.exists():
        raise serializers.ValidationError({field: f"{label} {value} is already used by another item."})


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
    sku = serializers.CharField(required=False, allow_blank=True)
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
        if not clean.get("supplierName") and extra.get("supplier"):
            clean["supplierName"] = extra["supplier"]
        validated = super().to_internal_value(clean)
        if extra:
            validated["extra"] = extra
        return validated

    def validate(self, attrs):
        attrs = super().validate(attrs)
        model = self.Meta.model
        if "sku" in attrs:
            _refuse_duplicate(self, model, "sku", attrs["sku"], "SKU")
        if "tag_number" in attrs:
            _refuse_duplicate(self, model, "tag_number", attrs["tag_number"], "Tag")
        return attrs

    def create(self, validated_data):
        from core.base import make_code
        if not str(validated_data.get("sku") or "").strip():
            validated_data["sku"] = make_code("JWL")
        if not str(validated_data.get("tag_number") or "").strip():
            validated_data["tag_number"] = make_code("TAG")
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("grossWeightGrams", "netWeightGrams", "diamondCarats", "costPrice", "sellingPrice"):
            data[k] = float(data[k] or 0)
        merged = self._merge_extra(instance, data)
        merged.setdefault("goldValue", 0)
        merged.setdefault("diamondValue", 0)
        return merged


class BullionStockSerializer(_ExtraMixin, serializers.ModelSerializer):
    batchNumber = serializers.CharField(source="batch_number", required=False, allow_blank=True)
    metalType = serializers.CharField(source="metal_type", required=False, allow_blank=True)
    metal = serializers.CharField(required=False, allow_blank=True)  # GOLD / SILVER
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
            "id", "batchNumber", "barcode", "metalType", "metal", "purityPercentage",
            "weightGrams", "fineWeightGrams", "ratePerGram", "totalPurchaseCost",
            "entryType", "supplierName", "voucherNumber", "location",
            "status", "pendingTransferId", "createdAt",
        ]

    def to_internal_value(self, data):
        known = set(self.Meta.fields) - {"id", "createdAt"}
        clean, extra = self._split_extra(data, known)
        if not clean.get("supplierName") and extra.get("supplier"):
            clean["supplierName"] = extra["supplier"]
        validated = super().to_internal_value(clean)
        if extra:
            validated["extra"] = extra
        # Gold or silver: as sent, else read from the type ("999 Silver Bar"), else gold.
        from core.metals import GOLD, norm_metal

        if "metal" in validated or "metal_type" in validated:
            sent = validated.get("metal")
            type_text = str(validated.get("metal_type") or "")
            validated["metal"] = norm_metal(sent, default=norm_metal("SILVER" if "SILVER" in type_text.upper() else "", default=GOLD))
        # Market rate sent with the bar: keep market value and discount with it.
        if extra.get("marketRatePerGram") not in (None, ""):
            from core.metals import market_discount_extra

            weight = validated.get("weight_grams", getattr(self.instance, "weight_grams", 0))
            rate = validated.get("rate_per_gram", getattr(self.instance, "rate_per_gram", 0))
            info = market_discount_extra(weight, rate, extra.get("marketRatePerGram"))
            if info:
                validated["extra"] = {**(getattr(self.instance, "extra", None) or {}), **extra, **info}
        return validated

    def _purchase_info(self, instance, merged):
        lookup = self.context.get("purchase_lookup")
        if not isinstance(lookup, dict):
            return None
        pid = str(merged.get("purchaseId") or "")
        vno = str(merged.get("voucherNumber") or instance.voucher_number or "").strip().upper()
        return lookup.get("by_id", {}).get(pid) or lookup.get("by_voucher", {}).get(vno)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        model = self.Meta.model
        if "batch_number" in attrs:
            _refuse_duplicate(self, model, "batch_number", attrs["batch_number"], "Batch number")
        return attrs

    def create(self, validated_data):
        from core.base import make_code
        if not str(validated_data.get("batch_number") or "").strip():
            is_silver = str(validated_data.get("metal") or "").upper() == "SILVER"
            validated_data["batch_number"] = make_code("SLV" if is_silver else "BULL")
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
        merged = self._merge_extra(instance, data)
        if not merged.get("supplier") and merged.get("supplierName"):
            merged["supplier"] = merged["supplierName"]
        # GST HSN code of the bar, from Settings > Company & Tax.
        if not merged.get("hsnCode"):
            from core.services.settings import tax_value
            merged["hsnCode"] = str(tax_value("hsnSilverBullion" if str(instance.metal or "").upper() == "SILVER" else "hsnGoldBullion",
                                              self.context.get("settings_data")))
        pinfo = self._purchase_info(instance, merged)
        if pinfo:
            merged.update(pinfo)
        return merged


class DiamondLotSerializer(_ExtraMixin, serializers.ModelSerializer):
    lotNumber = serializers.CharField(source="lot_number", required=False, allow_blank=True)
    sieveSize = serializers.CharField(source="sieve_size", required=False, allow_blank=True)
    totalCarats = serializers.DecimalField(source="total_carats", max_digits=10, decimal_places=3, required=False)
    availableCarats = serializers.DecimalField(source="available_carats", max_digits=10, decimal_places=3, required=False)
    pieces = serializers.IntegerField(source="total_pieces", required=False)
    availablePieces = serializers.IntegerField(source="available_pieces", required=False)
    ratePerCarat = serializers.DecimalField(source="rate_per_carat", max_digits=14, decimal_places=2, required=False)
    supplierName = serializers.CharField(source="supplier_name", required=False, allow_blank=True)
    voucherNumber = serializers.CharField(source="voucher_number", required=False, allow_blank=True)
    pendingTransferId = serializers.CharField(source="pending_transfer_id", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = DiamondLot
        fields = [
            "id", "lotNumber", "barcode", "classification", "shape", "color",
            "clarity", "sieveSize", "totalCarats", "availableCarats",
            "pieces", "availablePieces", "ratePerCarat", "supplierName", "voucherNumber",
            "location", "status", "pendingTransferId", "createdAt",
        ]

    def to_internal_value(self, data):
        known = set(self.Meta.fields) - {"id", "createdAt"}
        clean, extra = self._split_extra(data, known)
        if not clean.get("supplierName") and extra.get("supplier"):
            clean["supplierName"] = extra["supplier"]
        validated = super().to_internal_value(clean)
        if extra:
            validated["extra"] = extra
        return validated

    def validate(self, attrs):
        attrs = super().validate(attrs)
        model = self.Meta.model
        if "lot_number" in attrs:
            _refuse_duplicate(self, model, "lot_number", attrs["lot_number"], "Lot number")
        return attrs

    def create(self, validated_data):
        from core.base import make_code
        if not str(validated_data.get("lot_number") or "").strip():
            validated_data["lot_number"] = make_code("DIA")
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
        merged = self._merge_extra(instance, data)
        if not merged.get("supplier") and merged.get("supplierName"):
            merged["supplier"] = merged["supplierName"]
        merged.setdefault("diamondType", merged.get("classification") or "Moissanite")
        merged.setdefault("totalPieces", merged.get("pieces") or 0)
        merged.setdefault(
            "totalLotValue",
            round(float(merged.get("totalCarats") or 0) * float(merged.get("ratePerCarat") or 0), 2),
        )
        lookup = self.context.get("purchase_lookup")
        if isinstance(lookup, dict):
            pid = str(merged.get("purchaseId") or "")
            vno = str(merged.get("voucherNumber") or instance.voucher_number or "").strip().upper()
            pinfo = lookup.get("by_id", {}).get(pid) or lookup.get("by_voucher", {}).get(vno)
            if pinfo:
                merged.update(pinfo)
        return merged


class InventoryCountSessionSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source="session_code", read_only=True)
    countedItems = serializers.JSONField(source="counted_items", read_only=True)
    startedAt = serializers.DateTimeField(source="started_at", read_only=True)
    finishedAt = serializers.DateTimeField(source="finished_at", read_only=True)

    class Meta:
        model = InventoryCountSession
        fields = ["id", "status", "startedAt", "finishedAt", "countedItems", "scans"]


class DiamondCertificateSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    certNumber = serializers.CharField(source="cert_number")
    stoneType = serializers.CharField(source="stone_type", required=False, default="Lab-Grown Diamond")
    cutGrade = serializers.CharField(source="cut_grade", required=False, allow_blank=True, default="Excellent")
    laserInscription = serializers.CharField(source="laser_inscription", required=False, allow_blank=True, default="")
    rapPriceUsd = serializers.FloatField(source="rap_price_usd", required=False, default=0)
    discountPct = serializers.FloatField(source="discount_pct", required=False, default=0)
    finalPriceInr = serializers.FloatField(source="final_price_inr", required=False, default=0)
    diamondLotId = serializers.CharField(source="diamond_lot_id", required=False, allow_blank=True, default="")
    jewellerySku = serializers.CharField(source="jewellery_sku", required=False, allow_blank=True, default="")
    certUrl = serializers.CharField(source="cert_url", required=False, allow_blank=True, default="")

    class Meta:
        from inventory.models import DiamondCertificate
        model = DiamondCertificate
        fields = [
            "id", "certNumber", "lab", "stoneType", "shape", "carat", "color", "clarity",
            "cutGrade", "polish", "symmetry", "fluorescence", "laserInscription",
            "rapPriceUsd", "discountPct", "finalPriceInr", "diamondLotId", "jewellerySku",
            "certUrl", "status", "notes", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["carat"] = float(data.get("carat") or 0)
        return data


class StoneAssortmentLogSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    assortmentNumber = serializers.CharField(source="assortment_number")
    assortmentDate = serializers.CharField(source="assortment_date")
    actionType = serializers.CharField(source="action_type")
    sourceLotId = serializers.SerializerMethodField()
    sourceLotNumber = serializers.SerializerMethodField()
    targetLotId = serializers.SerializerMethodField()
    targetLotNumber = serializers.SerializerMethodField()
    sourceCarats = serializers.FloatField(source="source_carats")
    sourcePieces = serializers.IntegerField(source="source_pieces")
    outputCarats = serializers.FloatField(source="output_carats")
    outputPieces = serializers.IntegerField(source="output_pieces")
    lossCarats = serializers.FloatField(source="loss_carats")

    class Meta:
        from inventory.models import StoneAssortmentLog
        model = StoneAssortmentLog
        fields = [
            "id", "assortmentNumber", "assortmentDate", "actionType",
            "sourceLotId", "sourceLotNumber", "targetLotId", "targetLotNumber",
            "sourceCarats", "sourcePieces", "outputCarats", "outputPieces", "lossCarats", "notes", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def get_sourceLotId(self, obj):
        return str(obj.source_lot_id)

    def get_sourceLotNumber(self, obj):
        return obj.source_lot.lot_number if obj.source_lot_id else ""

    def get_targetLotId(self, obj):
        return str(obj.target_lot_id) if obj.target_lot_id else ""

    def get_targetLotNumber(self, obj):
        return obj.target_lot.lot_number if obj.target_lot_id else ""
