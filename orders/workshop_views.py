from decimal import Decimal
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView, make_code, now_iso
from orders.models import CastingTree, WorkshopRecoveryEntry


class CastingTreeSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    treeNumber = serializers.CharField(source="tree_number", required=False)
    castDate = serializers.CharField(source="cast_date", required=False)
    karigarName = serializers.CharField(source="karigar_name", required=False, allow_blank=True, default="")
    waxTreeGrams = serializers.FloatField(source="wax_tree_grams", required=False, default=0)
    goldIssuedGrams = serializers.FloatField(source="gold_issued_grams", required=False, default=0)
    castedTreeGrams = serializers.FloatField(source="casted_tree_grams", required=False, default=0)
    piecesRecoveredGrams = serializers.FloatField(source="pieces_recovered_grams", required=False, default=0)
    sprueScrapGrams = serializers.FloatField(source="sprue_scrap_grams", required=False, default=0)
    castingLossGrams = serializers.FloatField(source="casting_loss_grams", required=False, default=0)
    orderNumbers = serializers.JSONField(source="order_numbers", required=False, default=list)

    class Meta:
        model = CastingTree
        fields = [
            "id", "treeNumber", "castDate", "karigarName", "purity", "waxTreeGrams",
            "goldIssuedGrams", "castedTreeGrams", "piecesRecoveredGrams",
            "sprueScrapGrams", "castingLossGrams", "orderNumbers", "status", "notes", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def create(self, validated_data):
        validated_data.setdefault("tree_number", make_code("TREE"))
        validated_data.setdefault("cast_date", now_iso()[:10])
        issued = Decimal(str(validated_data.get("gold_issued_grams") or 0))
        pieces = Decimal(str(validated_data.get("pieces_recovered_grams") or 0))
        sprue = Decimal(str(validated_data.get("sprue_scrap_grams") or 0))
        if issued > 0 and (pieces > 0 or sprue > 0) and not validated_data.get("casting_loss_grams"):
            validated_data["casting_loss_grams"] = max(Decimal("0.000"), issued - (pieces + sprue))
        return super().create(validated_data)

    def update(self, instance, validated_data):
        issued = Decimal(str(validated_data.get("gold_issued_grams", instance.gold_issued_grams) or 0))
        pieces = Decimal(str(validated_data.get("pieces_recovered_grams", instance.pieces_recovered_grams) or 0))
        sprue = Decimal(str(validated_data.get("sprue_scrap_grams", instance.sprue_scrap_grams) or 0))
        if issued > 0 and (pieces > 0 or sprue > 0):
            validated_data.setdefault("casting_loss_grams", max(Decimal("0.000"), issued - (pieces + sprue)))
        return super().update(instance, validated_data)


class WorkshopRecoverySerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    recoveryNumber = serializers.CharField(source="recovery_number", required=False)
    recoveryDate = serializers.CharField(source="recovery_date", required=False)
    karigarName = serializers.CharField(source="karigar_name", required=False, allow_blank=True, default="")
    recoveryType = serializers.CharField(source="recovery_type", required=False, default="FILING_GHAT")
    grossDustGrams = serializers.FloatField(source="gross_dust_grams", required=False, default=0)
    fineGoldRecoveredGrams = serializers.FloatField(source="fine_gold_recovered_grams", required=False, default=0)

    class Meta:
        model = WorkshopRecoveryEntry
        fields = [
            "id", "recoveryNumber", "recoveryDate", "karigarName", "recoveryType",
            "grossDustGrams", "fineGoldRecoveredGrams", "notes", "created_at",
        ]

    def get_id(self, obj):
        return str(obj.pk)

    def create(self, validated_data):
        validated_data.setdefault("recovery_number", make_code("GHAT"))
        validated_data.setdefault("recovery_date", now_iso()[:10])
        return super().create(validated_data)


class CastingTreeListCreateView(ERPListCreateAPIView):
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"
    serializer_class = CastingTreeSerializer

    def get_queryset(self):
        return CastingTree.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Casting tree saved.", 201)


class CastingTreeDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"
    serializer_class = CastingTreeSerializer

    def get_queryset(self):
        return CastingTree.objects.active()

    def get_object(self):
        pk = str(self.kwargs.get("pk") or "")
        obj = self.get_queryset().filter(pk=int(pk)).first() if pk.isdigit() else None
        if not obj:
            raise NotFound("Casting tree not found.")
        return obj

    def update(self, request, *args, **kwargs):
        obj = self.get_object()
        serializer = self.get_serializer(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Casting tree updated.")

    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        obj.is_active = False
        obj.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Casting tree deleted.")


class WorkshopRecoveryListCreateView(ERPListCreateAPIView):
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"
    serializer_class = WorkshopRecoverySerializer

    def get_queryset(self):
        return WorkshopRecoveryEntry.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self.respond(self.get_serializer(serializer.save()).data, "Workshop recovery logged.", 201)
