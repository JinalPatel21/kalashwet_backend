from django.db import transaction
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from core.base import ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView
from karigar.models import PartyAccount, PartyLedgerEntry, UpadEntry
from karigar.serializers import PartyAccountSerializer, PartyLedgerEntrySerializer, UpadEntrySerializer
from karigar.services.parties import bal_fields, find_ledger_entry
from karigar.services.upad import filter_upad_queryset, remove_upad_ledger, summarize_upad_rows, sync_upad_ledger


class KarigarsCollectionView(ERPListCreateAPIView):
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"
    serializer_class = PartyAccountSerializer

    def get_queryset(self):
        qs = PartyAccount.objects.active()
        party_type = self.request.query_params.get("partyType")
        if party_type and party_type != "ALL":
            if party_type == "MANUFACTURER_KARIGAR":
                qs = qs.filter(party_type__in=["MANUFACTURER_KARIGAR", "KARIGAR"])
            else:
                qs = qs.filter(party_type=party_type)
        return qs

    def list(self, request, *args, **kwargs):
        parties = list(self.get_queryset())
        serializer = self.get_serializer(parties, many=True)
        up_to = request.query_params.get("upTo") or None  # top-bar date: balances at the end of that day
        enriched = [{**row, **bal_fields(party, up_to=up_to)} for party, row in zip(parties, serializer.data)]
        return Response({"success": True, "count": len(enriched), "data": enriched})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        party = serializer.save()
        return self.respond(self.get_serializer(party).data, "Party account registered successfully.", 201)


class KarigarDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"
    serializer_class = PartyAccountSerializer

    def get_queryset(self):
        return PartyAccount.objects.active()

    def get_object(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        obj = self.get_queryset().filter(pk=int(lookup)).first() if lookup.isdigit() else None
        if not obj:
            raise NotFound("Party not found.")
        return obj

    def retrieve(self, request, *args, **kwargs):
        party = self.get_object()
        data = {**self.get_serializer(party).data, **bal_fields(party)}
        return self.respond(data)

    def update(self, request, *args, **kwargs):
        party = self.get_object()
        serializer = self.get_serializer(party, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Party account updated successfully.")

    def destroy(self, request, *args, **kwargs):
        party = self.get_object()
        party.is_active = False
        party.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Party account deleted successfully.")


class LedgersView(ERPListCreateAPIView):
    erp_module = "ledgers"
    erp_permission_key = "KARIGAR"
    serializer_class = PartyLedgerEntrySerializer

    def get_queryset(self):
        qs = PartyLedgerEntry.objects.active()
        party_type = self.request.query_params.get("partyType", "").strip()
        party_name = self.request.query_params.get("partyName", "").strip()
        if party_type and party_type.upper() != "ALL":
            qs = qs.filter(party_type__iexact=party_type)
        if party_name:
            qs = qs.filter(party_name__icontains=party_name)
        return qs

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entry = serializer.save()
        return self.respond(self.get_serializer(entry).data, "Ledger entry added.", 201)


class LedgerDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "ledgers"
    erp_permission_key = "KARIGAR"
    serializer_class = PartyLedgerEntrySerializer

    def get_object(self):
        entry = find_ledger_entry(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        if not entry:
            raise NotFound("Ledger entry not found.")
        return entry

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Ledger entry updated.")

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        from accounting.models import PartnerTransaction
        PartnerTransaction.objects.active().filter(extra__partyLedgerId=str(instance.pk)).update(is_active=False)
        return self.respond(message="Ledger entry deleted.")


class UpadView(ERPListCreateAPIView):
    erp_module = "upad"
    erp_permission_key = "ROZMEL"
    serializer_class = UpadEntrySerializer

    def get_queryset(self):
        return UpadEntry.objects.active()

    def list(self, request, *args, **kwargs):
        all_rows = self.get_serializer(self.get_queryset(), many=True).data
        filtered_qs = filter_upad_queryset(
            self.get_queryset(),
            upad_type=request.query_params.get("type"),
            person_name=request.query_params.get("personName"),
            month=request.query_params.get("month"),
        )
        rows = self.get_serializer(filtered_qs, many=True).data
        return Response({
            "success": True,
            "count": len(rows),
            "summary": summarize_upad_rows(all_rows),
            "data": rows,
        })

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        sync_upad_ledger(obj)
        return self.respond(self.get_serializer(obj).data, "Upad entry recorded.", 201)


class UpadDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "upad"
    erp_permission_key = "ROZMEL"
    serializer_class = UpadEntrySerializer

    def get_object(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        obj = UpadEntry.objects.active().filter(pk=int(lookup)).first() if lookup.isdigit() else None
        if not obj:
            raise NotFound("Upad record not found.")
        return obj

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        sync_upad_ledger(updated)
        return self.respond(self.get_serializer(updated).data, "Upad entry updated.")

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        remove_upad_ledger(instance)
        return self.respond(message="Upad record removed.")
