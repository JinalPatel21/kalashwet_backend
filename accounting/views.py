from django.db.models import Sum
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from accounting.models import BusinessLoan, Expense, OldGoldVoucher, PartnerTransaction, RefiningBatch
from accounting.serializers import (
    BusinessLoanSerializer, ExpenseSerializer, OldGoldVoucherSerializer,
    PartnerConfigSerializer, PartnerTransactionSerializer, RefiningBatchSerializer, RozmelEntrySerializer,
)
from accounting.services.loans import num
from accounting.services.old_gold import (
    create_old_gold_voucher, create_refining_batch, inward_refining_batch, reverse_voucher, summarize_vouchers,
)
from accounting.services.partners import (
    create_partner_transaction, get_partner_config_dict, partner_dashboard,
    save_partner_config, transfer_to_company,
)
from accounting.services.rozmel import build_rozmel_summary
from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView
from karigar.models import PartyLedgerEntry
from karigar.serializers import PartyLedgerEntrySerializer


class ExpensesView(ERPListCreateAPIView):
    erp_module = "expenses"
    erp_permission_key = "EXPENSES"
    serializer_class = ExpenseSerializer

    def get_queryset(self):
        queryset = Expense.objects.active()
        category = self.request.query_params.get("category", "").strip()
        if category and category.upper() != "ALL":
            queryset = queryset.filter(category__iexact=category)
        branch = self.request.query_params.get("branch", "").strip()
        if branch and branch.upper() != "ALL":
            from django.db.models import Q
            queryset = queryset.filter(Q(title__icontains=branch) | Q(notes__icontains=branch) | Q(paid_to__icontains=branch))
        return queryset

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "require_positive": True}

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        rows = self.get_serializer(queryset, many=True).data
        total = queryset.aggregate(total=Sum("amount"))["total"] or 0
        return Response({"success": True, "count": len(rows), "totalExpense": float(total), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        expense = serializer.save()
        return self.respond(self.get_serializer(expense).data, "Expense recorded successfully", 201)


class ExpenseDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "expenses"
    erp_permission_key = "EXPENSES"
    serializer_class = ExpenseSerializer

    def get_object(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        obj = Expense.objects.active().filter(pk=int(lookup)).first() if lookup.isdigit() else None
        if not obj:
            raise NotFound("Expense not found.")
        return obj

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "require_positive": True}

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Expense updated successfully")

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Expense deleted")


class LoansView(ERPListCreateAPIView):
    erp_module = "loans"
    erp_permission_key = "LOANS"
    serializer_class = BusinessLoanSerializer

    def get_queryset(self):
        return BusinessLoan.objects.active()

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        rows = self.get_serializer(queryset, many=True).data
        return Response({
            "success": True,
            "count": len(rows),
            "totalOutstanding": sum(num(row.get("outstandingPrincipal")) for row in rows),
            "totalMonthlyEmi": sum(num(row.get("monthlyEmiAmount")) for row in rows),
            "data": rows,
        })

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        loan = serializer.save()
        return self.respond(self.get_serializer(loan).data, "Loan registered successfully.", 201)


class LoanDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "loans"
    erp_permission_key = "LOANS"
    serializer_class = BusinessLoanSerializer

    def get_object(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        obj = BusinessLoan.objects.active().filter(pk=int(lookup)).first() if lookup.isdigit() else None
        if not obj:
            raise NotFound("Loan record not found.")
        return obj

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Loan details updated successfully.")

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Loan record deleted.")


class OldGoldView(ERPAPIView):
    erp_module = "old_gold"
    erp_permission_key = "OLD_GOLD"

    def get(self, request, pk=None):
        if pk:
            voucher = OldGoldVoucher.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
            return self.respond(OldGoldVoucherSerializer(voucher).data) if voucher else self.error("Voucher not found.", 404)
        rows = OldGoldVoucherSerializer(OldGoldVoucher.objects.active(), many=True).data
        return Response({"success": True, "count": len(rows), "summary": summarize_vouchers(rows), "data": rows})

    def post(self, request):
        voucher = create_old_gold_voucher(request.data)
        return Response({"success": True, "message": "Old gold voucher recorded.", "data": voucher, "voucher": voucher}, status=201)

    def delete(self, request, pk):
        voucher = reverse_voucher(pk)
        if not voucher:
            return self.error("Voucher not found.", 404)
        return self.respond(message="Old gold voucher deleted and its stock/ledger effects reversed.")


class RefiningBatchView(ERPAPIView):
    erp_module = "old_gold"
    erp_permission_key = "OLD_GOLD"
    action = ""

    def get(self, request):
        rows = RefiningBatchSerializer(RefiningBatch.objects.active(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def post(self, request, pk=None):
        if self.action == "inward":
            try:
                batch = inward_refining_batch(pk, request.data)
            except ValueError as exc:
                return self.error(str(exc), 400)
            if not batch:
                return self.error("Refining batch not found.", 404)
            return self.respond(batch, "Refined fine gold inwarded to Bullion Vault.")
        batch = create_refining_batch(request.data)
        return self.respond(batch, "Refining batch created.", status=201)


class PartnersView(ERPAPIView):
    erp_module = "partners"
    erp_permission_key = "PARTNERS"
    action = ""

    def get(self, request):
        return Response({"success": True, "data": partner_dashboard()})

    def put(self, request, pk=None):
        if pk:
            tx = PartnerTransaction.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
            if not tx:
                return self.error("Transaction not found.", 404)
            serializer = PartnerTransactionSerializer(tx, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            return self.respond(PartnerTransactionSerializer(updated).data, "Partner transaction updated.")

        serializer = PartnerConfigSerializer(
            data=request.data,
            context={"previous_config": get_partner_config_dict()},
        )
        serializer.is_valid(raise_exception=True)
        config = save_partner_config(serializer.validated_data["config"])
        return self.respond(config, "Partner configuration saved.")

    def post(self, request):
        row = create_partner_transaction(request.data)
        return Response({"success": True, "data": row, "transaction": row, "message": "Partner transaction recorded."}, status=201)

    def patch(self, request, pk):
        if self.action != "transfer-to-company":
            return self.error("Unknown partner transaction action.", 404)
        row = transfer_to_company(pk, request.data.get("reference"))
        if not row:
            return self.error("Transaction not found or already transferred.", 404)
        return self.respond(row, "Collection transferred to company.")

    def delete(self, request, pk):
        tx = PartnerTransaction.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
        if not tx:
            return self.error("Transaction not found.", 404)
        tx.is_active = False
        tx.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Partner transaction deleted.")


class RozmelView(ERPAPIView):
    erp_module = "rozmel"
    erp_permission_key = "ROZMEL"

    def get(self, request):
        data = build_rozmel_summary(
            selected_date=request.query_params.get("date"),
            mode=request.query_params.get("mode", "ALL"),
            date_from=request.query_params.get("from"),
            date_to=request.query_params.get("to"),
            all_dates=request.query_params.get("all") in ("1", "true", "True"),
        )
        return Response({"success": True, "data": data})


class RozmelEntryView(ERPListCreateAPIView):
    erp_module = "rozmel"
    erp_permission_key = "ROZMEL"
    serializer_class = PartyLedgerEntrySerializer

    def get_queryset(self):
        return PartyLedgerEntry.objects.active().filter(category__in=("ROZMEL_AAVAK", "ROZMEL_JAVAK"))

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        entry_serializer = RozmelEntrySerializer(data=request.data)
        entry_serializer.is_valid(raise_exception=True)
        entry = PartyLedgerEntry.objects.create(**entry_serializer.validated_data)
        return self.respond(self.get_serializer(entry).data, "Rozmel voucher recorded.", 201)


class RozmelEntryDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "rozmel"
    erp_permission_key = "ROZMEL"
    serializer_class = PartyLedgerEntrySerializer

    def get_object(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        qs = PartyLedgerEntry.objects.active().filter(category__in=("ROZMEL_AAVAK", "ROZMEL_JAVAK"))
        obj = qs.filter(pk=int(lookup)).first() if lookup.isdigit() else qs.filter(voucher_no=lookup).first()
        if not obj:
            raise NotFound("Manual Rozmel entry not found.")
        return obj

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        entry_serializer = RozmelEntrySerializer(data=request.data)
        entry_serializer.is_valid(raise_exception=True)
        for k, v in entry_serializer.validated_data.items():
            if k != "voucher_no":
                setattr(instance, k, v)
        instance.save()
        return self.respond(self.get_serializer(instance).data, "Rozmel entry updated.")

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        return self.respond(message="Rozmel entry deleted.")
