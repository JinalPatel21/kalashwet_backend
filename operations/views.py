from rest_framework.response import Response

from core.base import ERPAPIView
from operations.services import (
    auto_match_bank_lines,
    create_operations_resource,
    delete_operations_resource,
    finance_summary,
    import_bank_statement_csv,
    list_operations_resource,
    operations_desk,
    post_finance_source,
    preview_einvoice,
    record_supplier_payment,
    register_einvoice,
    update_item_huid,
    update_operations_resource,
)


class OperationsView(ERPAPIView):
    erp_module = "OPERATIONS"
    erp_permission_key = "OPERATIONS"
    resource = None
    action = None

    def get(self, request, pk=None, category=None, invoice_id=None, kind=None, source_id=None):
        if self.action == "desk":
            return self.respond(operations_desk())
        if self.action == "finance_summary":
            return self.respond(finance_summary())
        if self.action == "einvoice_preview":
            preview = preview_einvoice(invoice_id)
            if not preview:
                return self.error("Invoice not found", status=404)
            return self.respond(preview)
        rows = list_operations_resource(self.resource, request.query_params)
        return Response({"success": True, "count": len(rows), "data": rows})

    def post(self, request, pk=None, category=None, invoice_id=None, kind=None, source_id=None):
        if self.action == "bank_import_csv":
            try:
                res = import_bank_statement_csv(request.data.get("csv"), bank_account=request.data.get("bankAccount") or "Primary Current Account")
            except ValueError as exc:
                return self.error(str(exc), status=400)
            return self.respond(res, f"Imported {res['importedCount']} bank statement line(s).", status=201)

        if self.action == "bank_auto_match":
            res = auto_match_bank_lines()
            return self.respond(res, f"Auto-reconciled {res['matchedCount']} bank line(s).")

        if self.action == "einvoice_register":
            try:
                record = register_einvoice(invoice_id, request.data)
            except ValueError as exc:
                return self.error(str(exc), status=400)
            if not record:
                return self.error("Invoice not found", status=404)
            return self.respond(record, "E-Invoice registered")

        if self.action == "finance_post_existing":
            try:
                journal = post_finance_source(kind, source_id)
            except ValueError as exc:
                return self.error(str(exc), status=400)
            if not journal:
                return self.error("Source record not found", status=404)
            return self.respond(journal, "Source posted to journal", status=201)

        if self.action == "supplier_payment":
            try:
                result = record_supplier_payment(pk, request.data)
            except ValueError as exc:
                return self.error(str(exc), status=400)
            if not result:
                return self.error("Supplier not found", status=404)
            return self.respond(result, "Supplier payment recorded", status=201)

        resource = "purchases" if self.action == "receive_purchase" else self.resource
        try:
            item = create_operations_resource(resource, request.data)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        return self.respond(item, status=201)

    def patch(self, request, pk=None, category=None, invoice_id=None, kind=None, source_id=None):
        if self.action == "update_huid":
            item = update_item_huid(category, pk, request.data)
            if not item:
                return self.error("Inventory item not found", status=404)
            return self.respond(item, "HUID updated")

        item = update_operations_resource(self.resource, pk, action=self.action, payload=request.data)
        if not item:
            return self.error("Record not found", status=404)
        return self.respond(item)

    def put(self, request, pk=None, category=None, invoice_id=None, kind=None, source_id=None):
        return self.patch(request, pk=pk, category=category, invoice_id=invoice_id, kind=kind, source_id=source_id)

    def delete(self, request, pk=None, category=None, invoice_id=None, kind=None, source_id=None):
        try:
            deleted = delete_operations_resource(self.resource, pk)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        if not deleted:
            return self.error("Record not found", status=404)
        return self.respond({"id": str(pk)}, "Deleted")


class PurchaseReturnView(ERPAPIView):
    """GET list of debit notes; POST send goods back to a supplier (debit note)."""
    erp_module = "OPERATIONS"
    erp_permission_key = "OPERATIONS"

    def get(self, request, pk=None):
        from operations.models import PurchaseReceipt
        from operations.purchase_returns import lines_for_screen, list_purchase_returns, purchase_due

        if pk:
            # One purchase bill's lines, with what can still go back.
            receipt = PurchaseReceipt.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
            if receipt is None:
                return self.error("Purchase bill not found", status=404)
            return self.respond({"lines": lines_for_screen(receipt), "dueAmount": float(purchase_due(receipt))})
        return self.respond(list_purchase_returns())

    def post(self, request, pk=None):
        from operations.purchase_returns import create_purchase_return, serialize

        ret = create_purchase_return(request.data)
        message = f"Debit note {ret.debit_note_number} saved."
        if ret.refund_amount:
            message += f" Supplier pays back ₹{float(ret.refund_amount):,.0f} ({ret.refund_mode})."
        return self.respond(serialize(ret), message, status=201)


class SupplierRateBookingView(ERPAPIView):
    """GET list / POST book; POST .../collect; PATCH .../<pk>/cancel."""
    erp_module = "OPERATIONS"
    erp_permission_key = "OPERATIONS"
    action = None

    def get(self, request, pk=None):
        from operations.rate_bookings import list_bookings
        return self.respond(list_bookings(request.query_params.get("status") or None))

    def post(self, request, pk=None):
        from operations.rate_bookings import collect_bookings, create_booking
        try:
            if self.action == "collect":
                return self.respond(collect_bookings(request.data), "Gold collected and purchase bill saved", status=201)
            return self.respond(create_booking(request.data), "Rate booked", status=201)
        except ValueError as exc:
            return self.error(str(exc), status=400)

    def patch(self, request, pk=None):
        from operations.rate_bookings import cancel_booking
        try:
            booking = cancel_booking(pk)
        except ValueError as exc:
            return self.error(str(exc), status=400)
        if not booking:
            return self.error("Booking not found", status=404)
        return self.respond(booking, "Booking cancelled")
