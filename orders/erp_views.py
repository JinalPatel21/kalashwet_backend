from datetime import date
from decimal import Decimal
from django.db import transaction
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListAPIView, make_code, now_iso
from karigar.models import PartyLedgerEntry
from orders.models import JobCard, ManufacturingOrder
from orders.serializer import JobCardSerializer
from orders.utils import find_manufacturing_order, order_payload, save_manufacturing_order, update_job_card_stage


class ERPOrdersView(ERPAPIView):
    erp_module = "orders"
    erp_permission_key = "ORDERS"
    action = ""

    def get(self, request, pk=None):
        queryset = ManufacturingOrder.objects.active()
        if pk:
            item = find_manufacturing_order(pk)
            return self.respond(order_payload(item)) if item else self.error("Order not found.", 404)
        rows = [order_payload(x) for x in queryset]
        return Response({"success": True, "count": len(rows), "orders": rows, "data": rows})

    def post(self, request, pk=None):
        if self.action:
            return self._workflow(request, pk, self.action)
        instance = save_manufacturing_order(request.data)
        payload = order_payload(instance)
        return self.respond(payload, "Order created.", 201, order=payload)

    def put(self, request, pk):
        instance = find_manufacturing_order(pk)
        if not instance:
            return self.error("Order not found.", 404)
        updated = save_manufacturing_order(request.data, instance=instance)
        return self.respond(order_payload(updated), "Order updated.")

    def patch(self, request, pk):
        if self.action != "status":
            return self.error("Unsupported order action.", 404)
        instance = find_manufacturing_order(pk)
        if not instance:
            return self.error("Order not found.", 404)
        instance.status = request.data.get("status", instance.status)
        instance.save(update_fields=["status", "updated_at"])
        return self.respond(order_payload(instance), "Order status updated.")

    @transaction.atomic
    def delete(self, request, pk):
        instance = find_manufacturing_order(pk)
        if not instance:
            return self.error("Order not found.", 404)
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])
        JobCard.objects.active().filter(order=instance).update(is_active=False)
        return self.respond(message="Order deleted.")

    @transaction.atomic
    def _workflow(self, request, pk, action):
        instance = find_manufacturing_order(pk)
        if not instance:
            return self.error("Order not found.", 404)
        body = dict(request.data)
        workflow = dict(instance.workflow or {})
        now_ts = now_iso()

        if action == "issue-factory":
            instance.status = "IN_PRODUCTION"
            workflow["factoryIssue"] = {**body, "issuedAt": now_ts}
            JobCard.objects.create(
                job_card_number=make_code("JOB"),
                order=instance,
                order_number=instance.order_number,
                status="IN_PRODUCTION",
                stages=[],
                issued_at=now_ts,
            )
        elif action == "receive-factory":
            instance.status = "QC_PENDING"
            workflow["factoryReceipt"] = {**body, "receivedAt": now_ts}
        elif action == "inward-stock":
            instance.status = "READY_FOR_DELIVERY"
            workflow["stockInward"] = {**body, "inwardAt": now_ts}
        elif action == "deliver":
            instance.status = "DELIVERED"
            workflow["deliveredAt"] = now_ts
        elif action == "ship":
            instance.status = "SHIPPED"
            workflow["shipment"] = {**body, "shippedAt": now_ts}
        elif action == "generate-invoice":
            from billing.models import TaxInvoice
            invoice = TaxInvoice.objects.create(
                invoice_number=make_code("INV-KW"),
                invoice_date=date.today().isoformat(),
                status="UNPAID",
                order=instance,
                order_number=instance.order_number,
                customer_name=instance.customer_name,
                customer_phone=instance.customer_phone,
                items=instance.items or [],
                total_amount=instance.total_amount,
                subtotal=instance.subtotal,
            )
            workflow["invoiceId"] = str(invoice.pk)
        elif action == "collect-payment":
            amount = float(body.get("amount", 0) or 0)
            if amount <= 0:
                return self.error("Payment amount must be greater than zero.")
            mode = body.get("paymentMode") or body.get("mode", "Cash")
            payments = list(instance.payments or [])
            payments.append({
                "id": make_code("pay"),
                "amount": amount,
                "date": date.today().isoformat(),
                "mode": mode,
                "reference": body.get("reference"),
            })
            instance.payments = payments
            instance.paid_amount = Decimal(str(float(instance.paid_amount) + amount))
            instance.balance_due = Decimal(str(max(0.0, float(instance.total_amount) - float(instance.paid_amount) - float(instance.old_gold_adjustment))))
            PartyLedgerEntry.objects.create(
                voucher_no=make_code("LED"),
                entry_date=date.today().isoformat(),
                transaction_type="CREDIT",
                amount=Decimal(str(amount)),
                category="ORDER_PAYMENT",
                party_name=instance.customer_name or "Customer",
                party_type="CUSTOMER",
                description=f"Payment collected for {instance.order_number}",
                order_id=str(instance.pk),
                payment_mode=mode,
            )

        instance.workflow = workflow
        instance.save()
        return self.respond(order_payload(instance), "Order workflow updated.")


class UploadImageView(ERPAPIView):
    erp_module = "orders"
    erp_permission_key = "ORDERS"

    def post(self, request):
        image = request.FILES.get("image")
        if not image:
            return self.error("Image file is required.")
        if image.size > 8 * 1024 * 1024:
            return self.error("Image must be 8 MB or smaller.")
        from django.core.files.storage import default_storage
        saved = default_storage.save("erp/orders/images/" + image.name.replace(" ", "-"), image)
        url = default_storage.url(saved)
        return Response({"success": True, "imageUrl": url, "data": {"url": url}})


class JobCardsView(ERPListAPIView):
    erp_module = "jobcards"
    erp_permission_key = "ORDERS"
    serializer_class = JobCardSerializer

    def get_queryset(self):
        return JobCard.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})


class JobCardStageView(ERPAPIView):
    erp_module = "jobcards"
    erp_permission_key = "ORDERS"

    def patch(self, request, pk):
        job = update_job_card_stage(pk, request.data)
        if not job:
            return self.error("Job Card not found", 404)
        return self.respond(JobCardSerializer(job).data, "Job Card stage updated")
