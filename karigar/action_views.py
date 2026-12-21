from rest_framework.response import Response

from core.base import ERPAPIView
from karigar.serializers import PartyLedgerEntrySerializer
from karigar.services.parties import (
    balance_from_id, find_ledger_entry, material_balances, party_statement, record_party_action,
)
from karigar.services.upad import toggle_upad_settlement


class PartyStatementView(ERPAPIView):
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"

    def get(self, request, pk):
        statement = party_statement(pk, up_to=request.query_params.get("upTo") or None)
        return self.respond(statement) if statement else self.error("Party not found.", 404)


class PartyActionView(ERPAPIView):
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"
    action = ""

    def post(self, request, pk):
        voucher, error = record_party_action(pk, request.data, self.action)
        if error:
            return self.error(error, 404 if error == "Party not found." else 400)
        return Response(
            {
                "success": True,
                "message": "Party transaction recorded.",
                "voucher": voucher,
                "data": voucher,
                "balances": balance_from_id(pk),
            },
            status=201,
        )


class PartyLedgerAliasView(ERPAPIView):
    erp_module = "ledgers"
    erp_permission_key = "KARIGAR"

    def put(self, request, pk):
        instance = find_ledger_entry(pk)
        if not instance:
            return self.error("Ledger entry not found.", 404)
        serializer = PartyLedgerEntrySerializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(PartyLedgerEntrySerializer(updated).data, "Ledger entry updated.")

    def delete(self, request, pk):
        instance = find_ledger_entry(pk)
        if not instance:
            return self.error("Ledger entry not found.", 404)
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        from accounting.models import PartnerTransaction
        PartnerTransaction.objects.active().filter(extra__partyLedgerId=str(instance.pk)).update(is_active=False)
        return self.respond(message="Ledger entry deleted.")


class UpadSettleView(ERPAPIView):
    erp_module = "upad"
    erp_permission_key = "ROZMEL"

    def patch(self, request, pk):
        row = toggle_upad_settlement(pk)
        if row is None:
            return self.error("Upad record not found.", 404)
        return self.respond(row, f"Marked {row.get('personName')}'s Upad as {row.get('status')}")


class MaterialBalanceView(ERPAPIView):
    """GET /v1/karigars/material-balance - gold & diamonds held by each karigar."""
    erp_module = "karigars"
    erp_permission_key = "KARIGAR"

    def get(self, request):
        threshold = request.query_params.get("lossAlertPct")
        try:
            threshold = float(threshold) if threshold not in (None, "") else None
        except ValueError:
            return self.error("lossAlertPct must be a number.", 400)
        return self.respond(material_balances(threshold))
