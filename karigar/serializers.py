from datetime import date
from core.base import make_code
from rest_framework import serializers

from karigar.models import PartyAccount, PartyLedgerEntry, UpadEntry


class PartyAccountSerializer(serializers.ModelSerializer):
    firmName = serializers.CharField(source="firm_name", required=False, allow_blank=True)
    partyType = serializers.CharField(source="party_type", required=False)
    makingRatePerGram = serializers.DecimalField(source="making_rate_per_gram", max_digits=14, decimal_places=2, required=False)
    settingRatePerStone = serializers.DecimalField(source="setting_rate_per_stone", max_digits=14, decimal_places=2, required=False)
    goldPurities = serializers.JSONField(source="gold_purities", required=False)
    openingGoldBalanceGrams = serializers.DecimalField(source="opening_gold_balance_grams", max_digits=10, decimal_places=3, required=False)
    openingDiamondBalanceCts = serializers.DecimalField(source="opening_diamond_balance_cts", max_digits=10, decimal_places=3, required=False)
    openingDiamondBalancePcs = serializers.IntegerField(source="opening_diamond_balance_pcs", required=False)
    openingLedgerBalanceCash = serializers.DecimalField(source="opening_ledger_balance_cash", max_digits=14, decimal_places=2, required=False)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = PartyAccount
        fields = [
            "id", "name", "firmName", "partyType", "phone", "address", "city", "gstin",
            "makingRatePerGram", "settingRatePerStone", "goldPurities",
            "openingGoldBalanceGrams", "openingDiamondBalanceCts",
            "openingDiamondBalancePcs", "openingLedgerBalanceCash", "createdAt",
        ]

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        if not str(raw.get("name") or raw.get("firmName") or "").strip():
            raise serializers.ValidationError({"name": "Party or contact name is required."})
        raw["name"] = str(raw.get("name") or raw.get("firmName")).strip()
        known = set(self.Meta.fields) - {"id", "createdAt"}
        extra = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        for field in (
            "making_rate_per_gram", "setting_rate_per_stone", "opening_gold_balance_grams",
            "opening_diamond_balance_cts", "opening_diamond_balance_pcs", "opening_ledger_balance_cash",
        ):
            if field in validated and float(validated[field] or 0) < 0:
                raise serializers.ValidationError({field: "Value cannot be negative."})
        if "labourRates" in extra:
            from karigar.services.labour import clean_labour_rates
            rates, error = clean_labour_rates(extra["labourRates"])
            if error:
                raise serializers.ValidationError({"labourRates": error})
            extra["labourRates"] = rates
        if extra:
            validated["extra"] = extra
        return validated

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in (
            "makingRatePerGram", "settingRatePerStone", "openingGoldBalanceGrams",
            "openingDiamondBalanceCts", "openingLedgerBalanceCash",
        ):
            data[k] = float(data[k] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.extra or {}), **data}


class PartyLedgerEntrySerializer(serializers.ModelSerializer):
    voucherNo = serializers.CharField(source="voucher_no", required=False)
    partyId = serializers.SerializerMethodField()
    partyName = serializers.CharField(source="party_name", required=False)
    partyType = serializers.CharField(source="party_type", required=False)
    date = serializers.CharField(source="entry_date", required=False)
    transactionType = serializers.CharField(source="transaction_type", required=False)
    goldWeightGrams = serializers.DecimalField(source="gold_weight_grams", max_digits=10, decimal_places=3, required=False)
    netWeightGrams = serializers.DecimalField(source="net_weight_grams", max_digits=10, decimal_places=3, required=False)
    finishedWeightGrams = serializers.DecimalField(source="finished_weight_grams", max_digits=10, decimal_places=3, required=False)
    scrapWeightGrams = serializers.DecimalField(source="scrap_weight_grams", max_digits=10, decimal_places=3, required=False)
    goldLossGrams = serializers.DecimalField(source="gold_loss_grams", max_digits=10, decimal_places=3, required=False)
    diamondCarats = serializers.DecimalField(source="diamond_carats", max_digits=10, decimal_places=3, required=False)
    diamondPieces = serializers.IntegerField(source="diamond_pieces", required=False)
    paymentMode = serializers.CharField(source="payment_mode", required=False, allow_blank=True)
    goldPurity = serializers.CharField(source="gold_purity", required=False, allow_blank=True)
    metal = serializers.CharField(required=False, allow_blank=True)  # GOLD / SILVER
    jobCardNumber = serializers.CharField(source="job_card_number", required=False, allow_blank=True)
    designNumber = serializers.CharField(source="design_number", required=False, allow_blank=True)
    orderId = serializers.CharField(source="order_id", required=False, allow_blank=True)
    lotId = serializers.CharField(source="lot_id", required=False, allow_blank=True)
    bhavRatePerGram = serializers.DecimalField(source="bhav_rate_per_gram", max_digits=14, decimal_places=2, required=False)
    makingGoldGrams = serializers.DecimalField(source="making_gold_grams", max_digits=10, decimal_places=3, required=False)
    makingRatePerGram = serializers.DecimalField(source="making_rate_per_gram", max_digits=14, decimal_places=2, required=False)
    makingAmount = serializers.DecimalField(source="making_amount", max_digits=14, decimal_places=2, required=False)
    settingStoneCount = serializers.IntegerField(source="setting_stone_count", required=False)
    settingRatePerStone = serializers.DecimalField(source="setting_rate_per_stone", max_digits=14, decimal_places=2, required=False)
    settingAmount = serializers.DecimalField(source="setting_amount", max_digits=14, decimal_places=2, required=False)
    cadLaserCharges = serializers.DecimalField(source="cad_laser_charges", max_digits=14, decimal_places=2, required=False)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = PartyLedgerEntry
        fields = [
            "id", "voucherNo", "partyId", "partyName", "partyType", "date",
            "category", "transactionType", "amount", "goldWeightGrams", "netWeightGrams",
            "finishedWeightGrams", "scrapWeightGrams", "goldLossGrams",
            "diamondCarats", "diamondPieces", "paymentMode", "goldPurity", "metal",
            "jobCardNumber", "designNumber", "orderId", "lotId", "bhavRatePerGram",
            "makingGoldGrams", "makingRatePerGram", "makingAmount",
            "settingStoneCount", "settingRatePerStone", "settingAmount",
            "cadLaserCharges", "description", "notes", "createdAt",
        ]

    def get_partyId(self, obj):
        return str(obj.party_id) if obj.party_id else None

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        party_id = raw.pop("partyId", None)
        known = set(self.Meta.fields) - {"id", "partyId", "createdAt"}
        extra = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        for field in ("amount", "gold_weight_grams"):
            if field in validated and float(validated[field] or 0) < 0:
                raise serializers.ValidationError("Ledger amounts and weights cannot be negative.")
        if "metal" in validated or "gold_purity" in validated:
            from core.metals import metal_of_purity, norm_metal

            validated["metal"] = norm_metal(validated.get("metal"), default=metal_of_purity(validated.get("gold_purity") or ""))
        if party_id and str(party_id).isdigit():
            party = PartyAccount.objects.filter(pk=int(party_id)).first()
            if party:
                validated["party"] = party
        if extra:
            validated["extra"] = extra
        return validated

    def create(self, validated_data):
        if not validated_data.get("voucher_no"):
            validated_data["voucher_no"] = make_code("VOUCH")
        validated_data.setdefault("entry_date", date.today().isoformat())
        validated_data.setdefault("payment_mode", "Cash")
        validated_data.setdefault("description", "Ledger entry")
        validated_data["description"] = f"{validated_data['description']} [{validated_data['payment_mode']}]"
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in (
            "amount", "goldWeightGrams", "netWeightGrams", "finishedWeightGrams",
            "scrapWeightGrams", "goldLossGrams", "diamondCarats", "bhavRatePerGram",
            "makingGoldGrams", "makingRatePerGram", "makingAmount",
            "settingRatePerStone", "settingAmount", "cadLaserCharges",
        ):
            data[k] = float(data[k] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.extra or {}), **data}


class UpadEntrySerializer(serializers.ModelSerializer):
    voucherNo = serializers.CharField(source="voucher_no", required=False)
    personName = serializers.CharField(source="person_name")
    personType = serializers.CharField(source="person_type", required=False, allow_blank=True)
    upadType = serializers.CharField(source="upad_type", required=False)
    date = serializers.CharField(source="entry_date", required=False)
    paymentMode = serializers.CharField(source="payment_mode", required=False)
    settledAt = serializers.DateTimeField(source="settled_at", read_only=True)
    partnerTransactionId = serializers.CharField(source="partner_transaction_id", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = UpadEntry
        fields = [
            "id", "voucherNo", "personName", "personType", "upadType", "date",
            "amount", "paymentMode", "purpose", "notes", "status",
            "settledAt", "partnerTransactionId", "createdAt",
        ]

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        known = set(self.Meta.fields) - {"id", "settledAt", "createdAt"}
        extra = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if not str(validated.get("person_name") or "").strip():
            raise serializers.ValidationError({"personName": "Person name is required."})
        if float(validated.get("amount") or 0) <= 0:
            raise serializers.ValidationError({"amount": "Amount must be greater than zero."})
        if extra:
            validated["extra"] = extra
        return validated

    def create(self, validated_data):
        if not validated_data.get("voucher_no"):
            validated_data["voucher_no"] = make_code("UPD")
        validated_data.setdefault("entry_date", date.today().isoformat())
        validated_data.setdefault("upad_type", "PARTNER_DRAWINGS")
        validated_data.setdefault("payment_mode", "Cash")
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["amount"] = float(data["amount"] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.extra or {}), **data}
