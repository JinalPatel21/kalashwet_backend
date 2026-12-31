from datetime import date, timedelta
from decimal import Decimal
from rest_framework import serializers

from accounting.models import BusinessLoan, Expense, OldGoldVoucher, PartnerTransaction
from core.base import make_code
from core.services.partners_helper import DEFAULT_PARTNER_CONFIG


class ExpenseSerializer(serializers.ModelSerializer):
    paymentMode = serializers.CharField(source="payment_mode", required=False, default="Cash")
    paidTo = serializers.CharField(source="paid_to", required=False, allow_blank=True, default="Vendor")
    date = serializers.DateField(source="expense_date", required=False, default=date.today)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = Expense
        fields = ["id", "title", "category", "amount", "paymentMode", "paidTo", "date", "notes", "createdAt"]

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        known = set(self.Meta.fields) - {"id", "createdAt"}
        extra = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        # Normalize partner / bank metadata cleanly
        if "partnerId" in raw or "paidByPartner" in raw or "bankAccount" in raw or "paymentMode" in raw:
            from orders.utils import _resolve_partner_name

            current_extra = dict(getattr(self.instance, "extra", None) or {})
            mode_val = validated.get("payment_mode") or getattr(self.instance, "payment_mode", "Cash") or "Cash"
            is_cash = "cash" in str(mode_val).lower()
            raw_partner = next((v for v in (raw.get("partnerId"), raw.get("paidByPartner")) if v is not None), current_extra.get("paidByPartner", ""))
            partner_id, partner_name = _resolve_partner_name(raw_partner)
            bank_val = "" if is_cash else str(
                next((v for v in (raw.get("bankAccount"),) if v is not None), current_extra.get("bankAccount", "")) or ""
            ).strip()
            extra["paidByPartner"] = partner_id
            extra["paidByName"] = partner_name
            extra["partnerId"] = partner_id
            extra["bankAccount"] = bank_val
        if extra:
            validated["extra"] = extra
        return validated

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Enter an expense title.")
        return value

    def validate_category(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Choose an expense category.")
        return value

    def validate_amount(self, value):
        if self.context.get("require_positive") and value <= 0:
            raise serializers.ValidationError("Amount must be greater than zero.")
        return value

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        extra = dict(instance.extra or {})
        data["id"] = str(instance.pk)
        data["amount"] = float(instance.amount)
        data["date"] = instance.expense_date.isoformat()
        data["partnerId"] = extra.get("paidByPartner") or extra.get("partnerId") or ""
        data["paidByPartner"] = data["partnerId"]
        data["paidByName"] = extra.get("paidByName") or ""
        data["bankAccount"] = "" if "cash" in str(data.get("paymentMode") or "").lower() else (extra.get("bankAccount") or "")
        return {**extra, **data}


class BusinessLoanSerializer(serializers.ModelSerializer):
    bankOrLender = serializers.CharField(source="bank_or_lender", required=False, default="Bank Loan")
    loanType = serializers.CharField(source="loan_type", required=False, default="Machinery / Business Loan")
    totalPrincipal = serializers.DecimalField(source="total_principal", max_digits=14, decimal_places=2)
    interestRatePercent = serializers.DecimalField(source="interest_rate_percent", max_digits=6, decimal_places=2, required=False, default=0)
    tenureMonths = serializers.IntegerField(source="tenure_months", required=False, default=12)
    monthlyEmiAmount = serializers.DecimalField(source="monthly_emi_amount", max_digits=14, decimal_places=2, required=False, default=0)
    emisPaidCount = serializers.IntegerField(source="emis_paid_count", required=False)
    remainingEmis = serializers.IntegerField(source="remaining_emis", required=False)
    outstandingPrincipal = serializers.DecimalField(source="outstanding_principal", max_digits=14, decimal_places=2, required=False)
    nextDueDate = serializers.CharField(source="next_due_date", required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = BusinessLoan
        fields = [
            "id", "bankOrLender", "loanType", "totalPrincipal", "interestRatePercent",
            "tenureMonths", "monthlyEmiAmount", "emisPaidCount", "remainingEmis",
            "outstandingPrincipal", "nextDueDate", "status", "notes", "createdAt",
        ]

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        known = set(self.Meta.fields) - {"id", "createdAt"}
        extra = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if extra:
            validated["extra"] = extra
        return validated

    def validate(self, attrs):
        principal = float(attrs.get("total_principal", getattr(self.instance, "total_principal", 0)) or 0)
        rate = float(attrs.get("interest_rate_percent", getattr(self.instance, "interest_rate_percent", 0)) or 0)
        months = int(attrs.get("tenure_months", getattr(self.instance, "tenure_months", 12)) or 12)
        emi = float(attrs.get("monthly_emi_amount", getattr(self.instance, "monthly_emi_amount", 0)) or 0)

        if principal <= 0:
            raise serializers.ValidationError({"totalPrincipal": "Principal must be greater than zero."})
        if rate < 0:
            raise serializers.ValidationError({"interestRatePercent": "Interest rate cannot be negative."})
        if months < 1:
            raise serializers.ValidationError({"tenureMonths": "Tenure must be a positive whole number of months."})

        monthly_rate = rate / 1200
        if emi <= 0:
            emi = (
                round(principal * monthly_rate * (1 + monthly_rate) ** months / ((1 + monthly_rate) ** months - 1))
                if monthly_rate else round(principal / months)
            )
            attrs["monthly_emi_amount"] = Decimal(str(emi))

        if not self.instance:
            attrs.setdefault("emis_paid_count", 0)
            attrs.setdefault("remaining_emis", months)
            attrs.setdefault("outstanding_principal", Decimal(str(principal)))
            attrs.setdefault("next_due_date", (date.today() + timedelta(days=30)).isoformat())
            attrs.setdefault("status", "ACTIVE")
        return attrs

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for k in ("totalPrincipal", "interestRatePercent", "monthlyEmiAmount", "outstandingPrincipal"):
            data[k] = float(data[k] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.extra or {}), **data}


class OldGoldVoucherSerializer(serializers.ModelSerializer):
    voucherNumber = serializers.CharField(source="voucher_number")
    date = serializers.CharField(source="voucher_date")
    customer = serializers.SerializerMethodField()
    summary = serializers.SerializerMethodField()
    settlementType = serializers.CharField(source="settlement_type")
    relatedOrderNumber = serializers.CharField(source="related_order_number")
    stockDisposition = serializers.CharField(source="stock_disposition")
    paymentMode = serializers.CharField(source="payment_mode")
    paymentRef = serializers.CharField(source="payment_ref")
    metal = serializers.CharField(required=False)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = OldGoldVoucher
        fields = [
            "id", "voucherNumber", "date", "customer", "items", "summary",
            "settlementType", "relatedOrderNumber", "stockDisposition",
            "paymentMode", "paymentRef", "notes", "metal", "createdAt",
        ]

    def get_customer(self, obj):
        return {
            "name": obj.customer_name,
            "phone": obj.customer_phone,
            "city": obj.customer_city,
            "address": obj.customer_address,
        }

    def get_summary(self, obj):
        return {
            "totalGrossWeight": float(obj.total_gross_weight),
            "totalNetWeight": float(obj.total_net_weight),
            "totalFineGold": float(obj.total_fine_gold),
            "totalValuationAmount": float(obj.total_valuation_amount),
        }

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["id"] = str(instance.pk)
        return data


class PartnerConfigSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        return dict(data.items()) if hasattr(data, "items") else dict(data)

    def validate(self, attrs):
        previous = self.context.get("previous_config") or DEFAULT_PARTNER_CONFIG
        config = {}
        flat_fields = ("partner1Name", "partner1Phone", "partner2Name", "partner2Phone")

        if any(field in attrs for field in flat_fields):
            for key in ("partner1", "partner2"):
                old = previous.get(key) if isinstance(previous.get(key), dict) else {}
                name = str(attrs.get(f"{key}Name", old.get("name", ""))).strip()
                phone = str(attrs.get(f"{key}Phone", old.get("phone", ""))).strip()
                if not name:
                    raise serializers.ValidationError({f"{key}Name": f"{key.title()} name is required."})
                config[key] = {**old, "id": old.get("id") or ("p1" if key == "partner1" else "p2"), "name": name, "phone": phone}
        else:
            submitted = {k: dict(v) for k, v in attrs.items() if k in ("partner1", "partner2") and isinstance(v, dict)}
            for key, value in submitted.items():
                old = previous.get(key) if isinstance(previous.get(key), dict) else {}
                config[key] = {**old, **value, "id": value.get("id") or old.get("id") or ("p1" if key == "partner1" else "p2")}
            if len(config) < 2:
                raise serializers.ValidationError("Both partner accounts are required.")

        return {"config": config}


class PartnerTransactionSerializer(serializers.ModelSerializer):
    partnerId = serializers.CharField(source="partner_id", required=False, default="p1")
    partnerName = serializers.CharField(source="partner_name", required=False, allow_blank=True)
    type = serializers.CharField(source="tx_type", required=False, default="PERSONAL_COLLECTION")
    date = serializers.CharField(source="tx_date", required=False)
    transferReference = serializers.CharField(source="transfer_reference", required=False, allow_blank=True)
    transferredAt = serializers.DateTimeField(source="transferred_at", read_only=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = PartnerTransaction
        fields = [
            "id", "partnerId", "partnerName", "type", "amount", "date",
            "status", "description", "transferReference", "transferredAt", "createdAt",
        ]

    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        raw.pop("id", None)
        known = set(self.Meta.fields) - {"id", "transferredAt", "createdAt"}
        extra = {k: v for k, v in raw.items() if k not in known}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if "amount" in validated and float(validated["amount"] or 0) <= 0:
            raise serializers.ValidationError({"amount": "Transaction amount must be greater than zero."})
        if extra:
            validated["extra"] = extra
        return validated

    def create(self, validated_data):
        validated_data.setdefault("tx_date", date.today().isoformat())
        validated_data.setdefault("status", "HELD")
        extra = dict(validated_data.get("extra") or {})
        if not extra.get("voucherNo"):
            extra["voucherNo"] = make_code("PTX")
        validated_data["extra"] = extra
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data["extra"] = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        if "partner_id" in validated_data and not validated_data.get("partner_name"):
            from accounting.models import PartnerConfig
            cfg = PartnerConfig.objects.filter(partner_id=validated_data["partner_id"]).first()
            if cfg:
                validated_data["partner_name"] = cfg.name
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["amount"] = float(data["amount"] or 0)
        data["id"] = str(instance.pk)
        return {**(instance.extra or {}), **data}


class RozmelEntrySerializer(serializers.Serializer):
    def to_internal_value(self, data):
        raw = dict(data.items()) if hasattr(data, "items") else dict(data)
        try:
            amount = float(raw.get("amount", 0) or 0)
        except (TypeError, ValueError):
            raise serializers.ValidationError({"amount": "Enter a valid amount."})
        if amount <= 0:
            raise serializers.ValidationError({"amount": "Amount must be greater than zero."})
        default_type = "JAVAK" if raw.get("category") == "ROZMEL_JAVAK" else "AAVAK"
        entry_type = str(raw.get("entryType", default_type)).upper()
        if entry_type not in {"AAVAK", "JAVAK"}:
            raise serializers.ValidationError({"entryType": "Entry type must be AAVAK or JAVAK."})
        is_credit = entry_type == "AAVAK"
        pay_mode = raw.get("paymentMode") or "Cash"
        bank_acc = "" if "cash" in str(pay_mode).lower() else str(raw.get("bankAccount") or "").strip()
        extra_dict = {}
        if bank_acc:
            extra_dict["bankAccount"] = bank_acc
        raw_partner = raw.get("partnerId")
        if raw_partner is not None and str(raw_partner).strip():
            from orders.utils import _resolve_partner_name
            pid, pname = _resolve_partner_name(raw_partner)
            if pid:
                extra_dict["partnerId"] = pid
                extra_dict["partnerName"] = pname
        return {
            "voucher_no": raw.get("voucherNo") or make_code("ROZ"),
            "entry_date": raw.get("date") or date.today().isoformat(),
            "party_name": raw.get("accountName") or raw.get("partyName") or "Cash Account",
            "party_type": "CASHBOOK",
            "category": "ROZMEL_AAVAK" if is_credit else "ROZMEL_JAVAK",
            "transaction_type": "CREDIT" if is_credit else "DEBIT",
            "amount": Decimal(str(amount)),
            "payment_mode": pay_mode,
            "description": raw.get("description") or "Rozmel entry",
            "notes": raw.get("notes") or "",
            "extra": extra_dict,
        }


class RefiningBatchSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    batchNumber = serializers.CharField(source="batch_number", required=False)
    batchDate = serializers.CharField(source="batch_date", required=False)
    refineryName = serializers.CharField(source="refinery_name", required=False, default="Internal Tunch & Refinery")
    sourceVoucherIds = serializers.JSONField(source="source_voucher_ids", required=False, default=list)
    workshopDustGrams = serializers.FloatField(source="workshop_dust_grams", required=False, default=0)
    grossInputGrams = serializers.FloatField(source="gross_input_grams", required=False, default=0)
    expectedFineGrams = serializers.FloatField(source="expected_fine_grams", required=False, default=0)
    returnedFineGrams = serializers.FloatField(source="returned_fine_grams", required=False, default=0)
    assayPurityPct = serializers.FloatField(source="assay_purity_pct", required=False, default=99.9)
    meltingLossGrams = serializers.FloatField(source="melting_loss_grams", required=False, default=0)
    refiningCharges = serializers.FloatField(source="refining_charges", required=False, default=0)
    bullionBatchNumber = serializers.CharField(source="bullion_batch_number", required=False, allow_blank=True, default="")
    metal = serializers.CharField(required=False, default="GOLD")

    class Meta:
        from accounting.models import RefiningBatch
        model = RefiningBatch
        fields = [
            "id", "batchNumber", "batchDate", "refineryName", "sourceVoucherIds",
            "workshopDustGrams", "grossInputGrams", "expectedFineGrams", "returnedFineGrams",
            "assayPurityPct", "meltingLossGrams", "refiningCharges", "status",
            "bullionBatchNumber", "notes", "metal", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)
