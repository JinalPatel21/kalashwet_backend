from decimal import Decimal
from django.db import transaction
from django.db.models import Sum
from rest_framework.exceptions import NotFound, ValidationError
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
    create_partner_transaction, delete_partner_transaction, get_partner_config_dict, partner_dashboard,
    save_partner_config, sync_updated_partner_transaction, transfer_to_company,
)
from accounting.services.rozmel import build_rozmel_summary
from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView
from karigar.models import PartyLedgerEntry, UpadEntry
from karigar.serializers import PartyLedgerEntrySerializer
from karigar.services.upad import remove_upad_ledger, sync_upad_ledger


def _sync_rozmel_partner(entry):
    """Sync ROZMEL_AAVAK / ROZMEL_JAVAK into PartnerTransaction when a Partner handled it."""
    extra = dict(entry.extra or {})
    partner_id = str(extra.get("partnerId") or "").strip() if entry.is_active else ""
    partner_name = str(extra.get("partnerName") or partner_id).strip()
    existing = list(PartnerTransaction.objects.active().filter(extra__rozmelId=str(entry.pk)))
    if not partner_id or float(entry.amount or 0) <= 0:
        for ptx in existing:
            ptx.is_active = False
            ptx.save(update_fields=["is_active", "updated_at"])
        return
    for extra_ptx in existing[1:]:
        extra_ptx.is_active = False
        extra_ptx.save(update_fields=["is_active", "updated_at"])
    is_aavak = entry.category == "ROZMEL_AAVAK" or entry.transaction_type == "CREDIT"
    tx_type = "PERSONAL_COLLECTION" if is_aavak else "POCKET_EXPENSE"
    prefix = "Cash In" if is_aavak else "Cash Out"
    desc = f"{prefix} ({entry.party_name or 'Cashbook'}): {entry.description or entry.voucher_no}"
    ptx_extra = {
        "rozmelId": str(entry.pk),
        "voucherNo": entry.voucher_no,
        "paymentMode": entry.payment_mode or "Cash",
        "bankAccount": "" if "cash" in str(entry.payment_mode or "").lower() else str(extra.get("bankAccount") or ""),
    }
    if not existing:
        PartnerTransaction.objects.create(
            partner_id=partner_id,
            partner_name=partner_name,
            tx_type=tx_type,
            amount=entry.amount,
            tx_date=entry.entry_date,
            status="HELD",
            description=desc[:300],
            extra=ptx_extra,
        )
    else:
        ptx = existing[0]
        ptx.partner_id = partner_id
        ptx.partner_name = partner_name
        ptx.tx_type = tx_type
        ptx.amount = entry.amount
        ptx.tx_date = entry.entry_date
        ptx.description = desc[:300]
        ptx.extra = {**(ptx.extra or {}), **ptx_extra}
        ptx.save()


def _sync_expense_partner(expense):
    """Sync POCKET_EXPENSE in PartnerTransaction when a company expense is paid by a Partner."""
    extra = dict(expense.extra or {})
    partner_id = str(extra.get("paidByPartner") or "").strip() if expense.is_active else ""
    partner_name = str(extra.get("paidByName") or partner_id).strip()
    existing = list(PartnerTransaction.objects.active().filter(extra__expenseId=str(expense.pk)))
    if not partner_id or float(expense.amount or 0) <= 0:
        for ptx in existing:
            ptx.is_active = False
            ptx.save(update_fields=["is_active", "updated_at"])
        return

    for extra_ptx in existing[1:]:
        extra_ptx.is_active = False
        extra_ptx.save(update_fields=["is_active", "updated_at"])
    ptx = existing[0] if existing else None
    mode_val = expense.payment_mode or "Cash"
    bank_val = "" if "cash" in mode_val.lower() else str(extra.get("bankAccount") or "").strip()
    payee = (expense.paid_to or "").strip()
    desc = f"Expense ({expense.category}): {expense.title}" + (f" — Paid to {payee}" if payee else "")
    ptx_extra = {
        "expenseId": str(expense.pk),
        "paidTo": payee,
        "category": expense.category,
        "paymentMode": mode_val,
        "bankAccount": bank_val,
    }
    if ptx is None:
        PartnerTransaction.objects.create(
            partner_id=partner_id,
            partner_name=partner_name,
            tx_type="POCKET_EXPENSE",
            amount=expense.amount,
            tx_date=expense.expense_date.isoformat(),
            status="HELD",
            description=desc[:300],
            extra=ptx_extra,
        )
    else:
        ptx.partner_id = partner_id
        ptx.partner_name = partner_name
        ptx.amount = expense.amount
        ptx.tx_date = expense.expense_date.isoformat()
        ptx.description = desc[:300]
        ptx.extra = {**(ptx.extra or {}), **ptx_extra}
        ptx.save()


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

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        expense = serializer.save()
        _sync_expense_partner(expense)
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

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        _sync_expense_partner(updated)
        return self.respond(self.get_serializer(updated).data, "Expense updated successfully")

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        _sync_expense_partner(instance)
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
            word = "silver" if batch.get("metal") == "SILVER" else "gold"
            return self.respond(batch, f"Refined fine {word} inwarded to Bullion Vault.")
        try:
            batch = create_refining_batch(request.data)
        except ValueError as exc:
            return self.error(str(exc), 400)
        return self.respond(batch, "Refining batch created.", status=201)


class PartnersView(ERPAPIView):
    erp_module = "partners"
    erp_permission_key = "PARTNERS"
    action = ""

    def get(self, request):
        # ?upTo=YYYY-MM-DD: balances as at the end of that day (top-bar date).
        return Response({"success": True, "data": partner_dashboard(up_to=request.query_params.get("upTo") or None)})

    def put(self, request, pk=None):
        if pk:
            tx = PartnerTransaction.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
            if not tx:
                return self.error("Transaction not found.", 404)
            serializer = PartnerTransactionSerializer(tx, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            sync_updated_partner_transaction(updated)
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
        row = transfer_to_company(
            pk,
            request.data.get("reference"),
            payment_mode=request.data.get("paymentMode"),
            transfer_date=request.data.get("transferDate") or request.data.get("date"),
        )
        if not row:
            return self.error("Transaction not found or already transferred.", 404)
        return self.respond(row, "Collection transferred to company.")

    def delete(self, request, pk):
        if not delete_partner_transaction(pk):
            return self.error("Transaction not found.", 404)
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

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        entry_serializer = RozmelEntrySerializer(data=request.data)
        entry_serializer.is_valid(raise_exception=True)
        entry = PartyLedgerEntry.objects.create(**entry_serializer.validated_data)
        _sync_rozmel_partner(entry)
        return self.respond(self.get_serializer(entry).data, "Rozmel voucher recorded.", 201)


class RozmelEntryDetailView(ERPRetrieveUpdateDestroyAPIView):
    erp_module = "rozmel"
    erp_permission_key = "ROZMEL"
    serializer_class = PartyLedgerEntrySerializer

    def _source(self):
        qp = getattr(self.request, "query_params", {}) or {}
        data = self.request.data if isinstance(getattr(self.request, "data", None), dict) else {}
        return str(qp.get("source") or data.get("source") or "").strip().upper()

    @staticmethod
    def _sync_order_payment_change(order_id, delta_amount, category="", removed=False):
        if not str(order_id or "").isdigit():
            return
        from orders.models import ManufacturingOrder

        order = ManufacturingOrder.objects.active().select_for_update().filter(pk=int(order_id)).first()
        if not order:
            return
        new_paid = max(Decimal("0.00"), (order.paid_amount or Decimal("0.00")) + Decimal(str(delta_amount)))
        order.paid_amount = new_paid
        order.balance_due = max(
            Decimal("0.00"),
            (order.total_amount or Decimal("0.00")) - new_paid - (order.old_gold_adjustment or Decimal("0.00")),
        )
        meta = dict(order.metadata or {})
        if category == "ORDER_ADVANCE":
            if removed:
                from accounting.models import PartnerTransaction
                PartnerTransaction.objects.active().filter(extra__orderAdvanceId=str(order.pk)).update(is_active=False)
            for box_key in ("financials", "pricing"):
                if isinstance(meta.get(box_key), dict):
                    box = dict(meta[box_key])
                    if "advancePaid" in box:
                        cur = float(box.get("advancePaid") or 0)
                        box["advancePaid"] = 0 if removed else max(0.0, round(cur + float(delta_amount), 2))
                        meta[box_key] = box
            order.metadata = meta
        elif removed and category == "ORDER_PAYMENT" and isinstance(order.payments, list):
            target_amt = abs(float(delta_amount))
            payments = list(order.payments)
            for idx in range(len(payments) - 1, -1, -1):
                p = payments[idx]
                if isinstance(p, dict) and abs(float(p.get("amount") or 0) - target_amt) < 0.01:
                    payments.pop(idx)
                    break
            order.payments = payments
        order.save()

    def _resolve_target(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        source = self._source()

        if source == "OFFICE_EXPENSE":
            qs = Expense.objects.active()
            obj = qs.filter(pk=int(lookup)).first() if lookup.isdigit() else None
            if not obj:
                raise NotFound("Expense Rozmel entry not found.")
            return "OFFICE_EXPENSE", obj

        if source == "UPAD_DRAWINGS":
            qs = UpadEntry.objects.active()
            obj = qs.filter(pk=int(lookup)).first() if lookup.isdigit() else qs.filter(voucher_no=lookup).first()
            if not obj:
                raise NotFound("Upad Rozmel entry not found.")
            return "UPAD_DRAWINGS", obj

        qs = PartyLedgerEntry.objects.active()
        obj = qs.filter(pk=int(lookup)).first() if lookup.isdigit() else qs.filter(voucher_no=lookup).first()
        if not obj:
            raise NotFound("Rozmel entry not found.")
        return "PARTY_LEDGER", obj

    def get_object(self):
        _, obj = self._resolve_target()
        return obj

    def retrieve(self, request, *args, **kwargs):
        source, obj = self._resolve_target()
        if source == "OFFICE_EXPENSE":
            return self.respond(ExpenseSerializer(obj).data)
        if source == "UPAD_DRAWINGS":
            from karigar.serializers import UpadEntrySerializer
            return self.respond(UpadEntrySerializer(obj).data)
        return self.respond(self.get_serializer(obj).data)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        source, instance = self._resolve_target()
        raw = dict(request.data.items()) if hasattr(request.data, "items") else dict(request.data)

        if source == "OFFICE_EXPENSE":
            exp_payload = {
                "title": raw.get("description") or raw.get("title") or instance.title,
                "category": raw.get("category") or instance.category,
                "amount": raw.get("amount", instance.amount),
                "date": raw.get("date", str(instance.expense_date)),
                "paidTo": raw.get("accountName") or raw.get("paidTo") or instance.paid_to,
                "paymentMode": raw.get("paymentMode") or instance.payment_mode,
                "notes": raw.get("notes", instance.notes),
                **({"bankAccount": raw.get("bankAccount")} if "bankAccount" in raw else {}),
                **({"partnerId": raw.get("partnerId")} if "partnerId" in raw else {}),
            }
            serializer = ExpenseSerializer(instance, data=exp_payload, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            _sync_expense_partner(updated)
            return self.respond(ExpenseSerializer(updated).data, "Rozmel expense entry updated.")

        if source == "UPAD_DRAWINGS":
            from karigar.serializers import UpadEntrySerializer
            upad_payload = {
                "personName": raw.get("accountName") or raw.get("personName") or instance.person_name,
                "amount": raw.get("amount", instance.amount),
                "date": raw.get("date", instance.entry_date),
                "paymentMode": raw.get("paymentMode") or instance.payment_mode,
                "purpose": raw.get("description") or raw.get("purpose") or instance.purpose,
                "notes": raw.get("notes", instance.notes),
                **({"bankAccount": raw.get("bankAccount")} if "bankAccount" in raw else {}),
            }
            serializer = UpadEntrySerializer(instance, data=upad_payload, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            sync_upad_ledger(updated)
            return self.respond(UpadEntrySerializer(updated).data, "Rozmel Upad entry updated.")

        if instance.category in ("ROZMEL_AAVAK", "ROZMEL_JAVAK"):
            entry_serializer = RozmelEntrySerializer(data=raw)
            entry_serializer.is_valid(raise_exception=True)
            for k, v in entry_serializer.validated_data.items():
                if k == "extra":
                    merged_extra = {**(instance.extra or {}), **(v or {})}
                    if "cash" in str(raw.get("paymentMode") or "").lower():
                        merged_extra["bankAccount"] = ""
                    if "partnerId" in raw and not str(raw.get("partnerId") or "").strip():
                        merged_extra.pop("partnerId", None)
                        merged_extra.pop("partnerName", None)
                    instance.extra = merged_extra
                elif k != "voucher_no":
                    setattr(instance, k, v)
            instance.save()
            _sync_rozmel_partner(instance)
            return self.respond(self.get_serializer(instance).data, "Rozmel entry updated.")

        try:
            new_amount = Decimal(str(raw.get("amount", instance.amount)))
        except Exception:
            raise ValidationError({"amount": "Enter a valid amount."})
        if new_amount <= 0:
            raise ValidationError({"amount": "Amount must be greater than zero."})

        old_amount = instance.amount or Decimal("0.00")
        instance.entry_date = str(raw.get("date") or instance.entry_date)
        instance.party_name = str(raw.get("accountName") or raw.get("partyName") or instance.party_name)
        instance.payment_mode = str(raw.get("paymentMode") or instance.payment_mode)
        if "bankAccount" in raw or "paymentMode" in raw:
            extra = dict(instance.extra or {})
            extra["bankAccount"] = "" if "cash" in instance.payment_mode.lower() else str(raw.get("bankAccount") or extra.get("bankAccount") or "").strip()
            instance.extra = extra
        instance.description = str(raw.get("description") if raw.get("description") is not None else instance.description)
        instance.notes = str(raw.get("notes") if raw.get("notes") is not None else instance.notes)
        instance.amount = new_amount
        instance.save()

        if instance.order_id and instance.category in ("ORDER_ADVANCE", "ORDER_PAYMENT"):
            self._sync_order_payment_change(instance.order_id, new_amount - old_amount, category=instance.category)

        return self.respond(self.get_serializer(instance).data, "Rozmel entry updated.")

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        source, instance = self._resolve_target()

        if source == "OFFICE_EXPENSE":
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
            _sync_expense_partner(instance)
            return self.respond(message="Expense entry deleted.")

        if source == "UPAD_DRAWINGS":
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
            remove_upad_ledger(instance)
            return self.respond(message="Upad entry deleted.")

        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        if instance.category in ("ROZMEL_AAVAK", "ROZMEL_JAVAK"):
            _sync_rozmel_partner(instance)
        if instance.category == "UPAD_DRAWINGS" and instance.voucher_no:
            UpadEntry.objects.active().filter(voucher_no=instance.voucher_no).update(is_active=False)
        if instance.order_id and instance.category in ("ORDER_ADVANCE", "ORDER_PAYMENT"):
            self._sync_order_payment_change(
                instance.order_id,
                -(instance.amount or Decimal("0.00")),
                category=instance.category,
                removed=True,
            )
        return self.respond(message="Rozmel entry deleted.")
