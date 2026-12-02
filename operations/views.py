from rest_framework.response import Response

from core.base import ERPAPIView
from operations.services import (
    create_operations_resource,
    delete_operations_resource,
    finance_summary,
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
        if self.action == "einvoice_register":
            record = register_einvoice(invoice_id, request.data)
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
        if not delete_operations_resource(self.resource, pk):
            return self.error("Record not found", status=404)
        return self.respond({"id": str(pk)}, "Deleted")
