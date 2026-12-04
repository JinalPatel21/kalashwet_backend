from datetime import date
from decimal import Decimal
from django.db import transaction
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListAPIView, make_code, now_iso
from karigar.models import PartyLedgerEntry
from orders.models import JobCard, ManufacturingOrder
from orders.serializer import JobCardSerializer
from orders.utils import (
    build_invoice_items_from_order,
    find_manufacturing_order,
    order_payload,
    save_manufacturing_order,
    update_job_card_stage,
)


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
        if str(instance.status).upper() in ("FACTORY_RECEIVED", "DELIVERED") and (instance.customer_phone or instance.customer_email):
            try:
                from crm.services import dispatch_notification
                dispatch_notification({
                    "channel": "WHATSAPP" if instance.customer_phone else "EMAIL",
                    "recipientName": instance.customer_name or "Valued Client",
                    "recipientContact": instance.customer_phone or instance.customer_email,
                    "triggerEvent": "ORDER_READY",
                    "reference": instance.order_number,
                    "messageBody": f"Namaste {instance.customer_name or 'Valued Client'}, your jewellery order {instance.order_number} is now {instance.status.replace('_', ' ').title()}.",
                })
            except Exception:
                pass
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
            instance.status = "IN_FACTORY_PRODUCTION"
            raw_gold_wt = max(0.0, float(body.get("issuedGoldWeight") or 0))
            dia_items = body.get("diamondItems") or []
            dia_cts = float(body.get("issuedDiamondCarats") or body.get("diamondCarats") or sum(float(i.get("carats") or 0) for i in dia_items))
            dia_pcs = int(float(body.get("issuedDiamondPieces") or body.get("diamondPieces") or sum(float(i.get("pieces") or 0) for i in dia_items)))
            workflow["factoryData"] = {
                **body,
                "issuedGoldWeight": raw_gold_wt,
                "issuedDiamondCarats": round(dia_cts, 3),
                "diamondCarats": round(dia_cts, 3),
                "issuedDiamondPieces": dia_pcs,
                "diamondPieces": dia_pcs,
                "issuedAt": now_ts,
            }
            gold_wt = Decimal(str(raw_gold_wt))
            karigar_name = body.get("karigarName") or "Workshop Karigar"
            karigar_id = str(body.get("karigarId") or "")
            if gold_wt > 0:
                from inventory.models import BullionStock, StockMovement
                bullion = BullionStock.objects.active().filter(status="IN_STOCK", weight_grams__gt=0).order_by("-weight_grams").first()
                if bullion:
                    deduct = min(bullion.weight_grams, gold_wt)
                    bullion.weight_grams = bullion.weight_grams - deduct
                    bullion.fine_weight_grams = max(Decimal("0"), bullion.fine_weight_grams - deduct)
                    if bullion.weight_grams <= 0:
                        bullion.status = "EXHAUSTED"
                    bullion.save(update_fields=["weight_grams", "fine_weight_grams", "status", "updated_at"])
                    StockMovement.objects.create(
                        category="bullion", item_id=str(bullion.pk), sku_or_lot=bullion.batch_number,
                        movement_type="FACTORY_ISSUE", weight_delta=-deduct,
                        reference_number=instance.order_number, note=f"Issued to {karigar_name}",
                    )
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-ISS"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=date.today().isoformat(),
                    category="GOLD_ISSUE",
                    transaction_type="DEBIT",
                    gold_weight_grams=gold_wt,
                    gold_purity=body.get("purity") or instance.purity or "18K",
                    order_id=str(instance.pk),
                    design_number=instance.design_number,
                    description=f"Gold issued for {instance.order_number}",
                )

            from inventory.models import DiamondLot, StockMovement as InvMovement
            dia_ledger_posted = 0
            for item in dia_items:
                lot_id = str(item.get("lotId") or "")
                cts = Decimal(str(round(max(0.0, float(item.get("carats") or 0)), 3)))
                pcs = max(0, int(float(item.get("pieces") or 0)))
                shape = str(item.get("shape") or "").strip()
                if cts <= 0 and pcs <= 0:
                    continue
                lot = DiamondLot.objects.active().filter(pk=int(lot_id)).first() if lot_id.isdigit() else None
                if lot:
                    lot.available_carats = max(Decimal("0"), lot.available_carats - cts)
                    lot.available_pieces = max(0, lot.available_pieces - pcs)
                    if lot.available_carats <= 0:
                        lot.status = "EXHAUSTED"
                    lot.save(update_fields=["available_carats", "available_pieces", "status", "updated_at"])
                    InvMovement.objects.create(
                        category="diamonds", item_id=str(lot.pk), sku_or_lot=lot.lot_number,
                        movement_type="FACTORY_ISSUE", carats_delta=-cts,
                        reference_number=instance.order_number, note=f"Issued to {karigar_name}",
                    )
                lot_extra = (lot.extra or {}) if lot else {}
                dia_type = str(item.get("diamondType") or (lot.classification if lot else "") or lot_extra.get("diamondType") or "Diamond")
                resolved_shape = shape or (lot.shape if lot else "") or "Round"
                sieve_size = str(item.get("sieveSize") or (lot.sieve_size if lot else "") or "")
                lot_num = str(item.get("lotNumber") or (lot.lot_number if lot else "") or "")
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-DIA"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=date.today().isoformat(),
                    category="DIAMOND_ISSUE",
                    transaction_type="DEBIT",
                    diamond_carats=cts,
                    diamond_pieces=pcs,
                    lot_id=str(lot.pk) if lot else lot_id,
                    order_id=str(instance.pk),
                    design_number=instance.design_number,
                    description=f"Issued {cts:.3f} ct ({pcs}p) {resolved_shape}{f' [{lot_num}]' if lot_num else ''} for {instance.order_number}",
                    extra={
                        "diamondType": dia_type,
                        "shape": resolved_shape,
                        "sieveSize": sieve_size,
                        "lotNumber": lot_num,
                    },
                )
                dia_ledger_posted += 1
            if dia_ledger_posted == 0 and dia_cts > 0:
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-DIA"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=date.today().isoformat(),
                    category="DIAMOND_ISSUE",
                    transaction_type="DEBIT",
                    diamond_carats=Decimal(str(round(dia_cts, 3))),
                    diamond_pieces=dia_pcs,
                    order_id=str(instance.pk),
                    design_number=instance.design_number,
                    description=f"Issued {dia_cts:.3f} ct ({dia_pcs}p) diamonds for {instance.order_number}",
                )

            cash_adv = Decimal(str(float(body.get("advanceCashPaid") or 0)))
            is_bhav_cut = bool(body.get("isBhavCut"))
            bhav_rate = Decimal(str(float(body.get("bhavRatePerGram") or 0)))
            bhav_grams = Decimal(str(float(body.get("bhavGoldGrams") or 0)))
            if is_bhav_cut and bhav_grams <= 0 and cash_adv > 0 and bhav_rate > 0:
                bhav_grams = Decimal(str(round(float(cash_adv) / float(bhav_rate), 3)))
            if cash_adv > 0 or (is_bhav_cut and bhav_grams > 0):
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-BHV" if is_bhav_cut else "KAR-ADV"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=date.today().isoformat(),
                    category="BHAV_CUT" if is_bhav_cut else "ADVANCE_PAID",
                    transaction_type="DEBIT",
                    amount=cash_adv,
                    gold_weight_grams=bhav_grams if is_bhav_cut else Decimal("0"),
                    gold_purity=(body.get("bhavPurity") or body.get("purity") or instance.purity or "24K") if is_bhav_cut else "",
                    bhav_rate_per_gram=bhav_rate if is_bhav_cut else Decimal("0"),
                    payment_mode=body.get("paymentMode") or "Cash",
                    order_id=str(instance.pk),
                    design_number=instance.design_number,
                    description=(
                        f"Bhav Cut ({bhav_grams:.3f}g @ ₹{bhav_rate:,.0f}/g) for {instance.order_number}"
                        if is_bhav_cut
                        else f"Workshop advance for {instance.order_number}"
                    ),
                )

            stage_names = [
                "CAD & 3D CAM Print",
                "Casting & Ghat Filing",
                "Diamond Setting",
                "Polishing & Rhodium",
                "Final QC & BIS Hallmarking",
            ]
            JobCard.objects.create(
                job_card_number=make_code("JOB"),
                order=instance,
                order_number=instance.order_number,
                status="IN_PRODUCTION",
                stages=[
                    {"name": s, "status": "IN_PROGRESS" if idx == 0 else "PENDING", "karigarName": karigar_name}
                    for idx, s in enumerate(stage_names)
                ],
                issued_at=now_ts,
            )
        elif action == "receive-factory":
            instance.status = "FACTORY_RECEIVED"
            prev_factory = dict(workflow.get("factoryData") or workflow.get("factoryIssue") or {})
            issued_wt = max(0.0, float(prev_factory.get("issuedGoldWeight") or 0))
            ret_wt = max(0.0, float(body.get("returnedGoldWeight") or 0))
            scrap_wt = max(0.0, float(body.get("returnedScrapWeight") or 0))
            ret_dia_cts = max(0.0, float(body.get("returnedDiamondCarats") or body.get("diamondCarats") or 0))
            ret_dia_pcs = max(0, int(float(body.get("returnedDiamondPieces") or body.get("diamondPieces") or 0)))
            loss_wt = max(0.0, round(issued_wt - ret_wt - scrap_wt, 3))
            workflow["factoryData"] = {**prev_factory, **body, "lossGrams": loss_wt, "receivedAt": now_ts}
            karigar_name = prev_factory.get("karigarName") or "Workshop Karigar"
            karigar_id = str(prev_factory.get("karigarId") or "")
            labour = float(body.get("goldMakingCharges") or 0) + float(body.get("diamondSettingCharges") or 0) + float(body.get("hallmarkFee") or 0)
            if ret_wt > 0 or scrap_wt > 0 or ret_dia_cts > 0 or ret_dia_pcs > 0 or labour > 0:
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-RET"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=date.today().isoformat(),
                    category="GOLD_RETURN",
                    transaction_type="CREDIT",
                    gold_weight_grams=Decimal(str(round(ret_wt + scrap_wt, 3))),
                    finished_weight_grams=Decimal(str(round(ret_wt, 3))),
                    scrap_weight_grams=Decimal(str(round(scrap_wt, 3))),
                    gold_loss_grams=Decimal(str(loss_wt)),
                    diamond_carats=Decimal(str(round(ret_dia_cts, 3))),
                    diamond_pieces=ret_dia_pcs,
                    amount=Decimal(str(round(labour, 2))),
                    making_amount=Decimal(str(round(float(body.get("goldMakingCharges") or 0), 2))),
                    setting_amount=Decimal(str(round(float(body.get("diamondSettingCharges") or 0), 2))),
                    order_id=str(instance.pk),
                    design_number=instance.design_number,
                    description=f"Factory receipt & QC for {instance.order_number}",
                )
            JobCard.objects.active().filter(order=instance).update(status="COMPLETED")
            if instance.customer_phone or instance.customer_email:
                try:
                    from crm.services import dispatch_notification
                    dispatch_notification({
                        "channel": "WHATSAPP" if instance.customer_phone else "EMAIL",
                        "recipientName": instance.customer_name or "Valued Client",
                        "recipientContact": instance.customer_phone or instance.customer_email,
                        "triggerEvent": "ORDER_READY",
                        "reference": instance.order_number,
                        "messageBody": f"Namaste {instance.customer_name or 'Valued Client'}, your bespoke piece for order {instance.order_number} has been received from workshop QC.",
                    })
                except Exception:
                    pass
        elif action == "inward-stock":
            instance.status = "IN_STOCK"
            from inventory.models import JewelleryStock, StockMovement
            factory_data = dict(workflow.get("factoryData") or {})
            meta_specs = dict((instance.metadata or {}).get("specs") or {})
            stock = JewelleryStock.objects.create(
                sku=body.get("sku") or make_code("KW"),
                tag_number=body.get("tagNumber") or make_code("TAG"),
                title=instance.title or "Bespoke Jewellery",
                category=meta_specs.get("category") or (instance.metadata or {}).get("category") or "Rings",
                gold_purity=factory_data.get("purity") or instance.purity or "18K",
                gross_weight_grams=Decimal(str(float(factory_data.get("returnedGrossWeight") or meta_specs.get("grossWeightGrams") or 0))),
                net_weight_grams=Decimal(str(float(factory_data.get("returnedGoldWeight") or meta_specs.get("netWeightGrams") or 0))),
                diamond_carats=Decimal(str(float(factory_data.get("diamondCarats") or meta_specs.get("diamondCarats") or 0))),
                cost_price=instance.cost_amount,
                selling_price=Decimal(str(float(body.get("valuation") or instance.total_amount or 0))),
                hallmark_number=body.get("hallmarkNumber") or "",
                location=body.get("location") or "Showroom Safe Box A",
                status="IN_STOCK",
            )
            StockMovement.objects.create(
                category="jewellery", item_id=str(stock.pk), sku_or_lot=stock.sku,
                movement_type="ORDER_INWARD", weight_delta=stock.net_weight_grams,
                carats_delta=stock.diamond_carats, reference_number=instance.order_number,
                note=f"Inwarded from {instance.order_number}",
            )
            workflow["stockData"] = {**body, "stockId": str(stock.pk), "status": "IN_STOCK", "inwardAt": now_ts}
        elif action == "deliver":
            instance.status = "DELIVERED"
            workflow["deliveryData"] = {**body, "deliveredAt": now_ts}
            stock_id = str((workflow.get("stockData") or {}).get("stockId") or "")
            if stock_id.isdigit():
                from inventory.models import JewelleryStock
                JewelleryStock.objects.active().filter(pk=int(stock_id)).update(status="SOLD")
        elif action == "ship":
            instance.status = "SHIPPED"
            workflow["shippingData"] = {**body, "shippedAt": now_ts}
        elif action == "generate-invoice":
            from billing.models import TaxInvoice
            from billing.serializers import TaxInvoiceSerializer
            from core.services.settings import get_settings_data

            settings_tax = (get_settings_data().get("tax") or {})
            gst_rate = float(settings_tax.get("gstRate") or 3.0)
            hsn_code = settings_tax.get("hsnCode") or "7113"
            meta = dict(instance.metadata or {})
            cust_meta = dict(meta.get("customer") or {})
            total_val = float(instance.total_amount or (meta.get("financials") or {}).get("totalAmount") or 0)
            paid_amt = float(instance.paid_amount or (meta.get("financials") or {}).get("advancePaid") or 0)
            taxable = round(total_val / (1 + gst_rate / 100.0), 2) if total_val > 0 else 0.0
            gst_amt = round(total_val - taxable, 2)
            cgst_amt = round(gst_amt / 2.0, 2)
            sgst_amt = round(gst_amt - cgst_amt, 2)
            pay_status = "PAID" if total_val > 0 and paid_amt >= total_val else ("PARTIAL" if paid_amt > 0 else "UNPAID")
            invoice_items = build_invoice_items_from_order(instance, taxable_total=taxable)

            customer_obj = {
                "name": instance.customer_name or cust_meta.get("name") or "",
                "phone": instance.customer_phone or cust_meta.get("phone") or "",
                "email": instance.customer_email or cust_meta.get("email") or "",
                "city": cust_meta.get("city") or "",
                "address": cust_meta.get("address") or cust_meta.get("city") or "",
                "gstin": cust_meta.get("gstin") or "URP",
                "partyType": "B2B" if cust_meta.get("gstin") and cust_meta.get("gstin") != "URP" else "B2C",
            }

            invoice = TaxInvoice.objects.create(
                invoice_number=make_code("INV-KW"),
                invoice_date=date.today().isoformat(),
                status=pay_status,
                payment_status=pay_status,
                order=instance,
                order_number=instance.order_number,
                customer_name=customer_obj["name"],
                customer_phone=customer_obj["phone"],
                customer_gstin="" if customer_obj["gstin"] == "URP" else customer_obj["gstin"],
                items=invoice_items,
                subtotal=Decimal(str(taxable)),
                taxable_amount=Decimal(str(taxable)),
                gst_rate=Decimal(str(gst_rate)),
                gst_amount=Decimal(str(gst_amt)),
                total_amount=Decimal(str(total_val)),
                paid_amount=Decimal(str(paid_amt)),
                metadata={
                    "invoiceType": "TAX_INVOICE",
                    "hsnCode": hsn_code,
                    "customer": customer_obj,
                    "orderSpecs": meta.get("specs") or {},
                    "cgstRate": gst_rate / 2.0,
                    "sgstRate": gst_rate / 2.0,
                    "cgstAmount": cgst_amt,
                    "sgstAmount": sgst_amt,
                    "igstAmount": 0.0,
                },
            )
            instance.status = "COMPLETED_INVOICED"
            workflow["invoiceId"] = str(invoice.pk)
            workflow["invoiceNumber"] = invoice.invoice_number
            instance.workflow = workflow
            instance.save()
            inv_data = TaxInvoiceSerializer(invoice).data
            return self.respond(order_payload(instance), "Tax invoice generated.", invoice=inv_data)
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
