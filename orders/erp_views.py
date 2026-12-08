import math
from datetime import date
from decimal import Decimal
from django.db import transaction
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListAPIView, make_code, now_iso
from karigar.models import PartyLedgerEntry
from orders.models import JobCard, ManufacturingOrder
from orders.serializer import JobCardSerializer
from inventory.services import StockRuleError
from orders.costing import order_cost_breakdown
from orders.utils import (
    build_invoice_items_from_order,
    find_manufacturing_order,
    order_payload,
    save_manufacturing_order,
    update_job_card_stage,
)


def _build_order_history(instance):
    """Complete audit dossier for one order: batches, diamond lots, karigar vouchers, movements, stock & invoice."""
    from django.db.models import Q
    from billing.models import TaxInvoice
    from inventory.models import BullionStock, DiamondLot, JewelleryStock, StockMovement
    from inventory.services import material_sources

    payload = order_payload(instance)
    workflow = dict(instance.workflow or {})
    factory_data = dict(workflow.get("factoryData") or workflow.get("factoryIssue") or {})
    stock_data = dict(workflow.get("stockData") or workflow.get("stockInward") or {})
    ref = instance.order_number

    movements_qs = StockMovement.objects.filter(reference_number=ref).order_by("created_at", "id")
    bullion_ids = [int(m.item_id) for m in movements_qs if m.category == "bullion" and str(m.item_id).isdigit()]
    diamond_ids = [int(m.item_id) for m in movements_qs if m.category == "diamonds" and str(m.item_id).isdigit()]
    jewel_ids = [int(m.item_id) for m in movements_qs if m.category == "jewellery" and str(m.item_id).isdigit()]

    bullion_map = {str(b.pk): b for b in BullionStock.objects.filter(pk__in=bullion_ids)}
    diamond_map = {str(d.pk): d for d in DiamondLot.objects.filter(pk__in=diamond_ids)}
    jewel_map = {str(j.pk): j for j in JewelleryStock.objects.filter(pk__in=jewel_ids)}

    movements = []
    for m in movements_qs:
        meta = {}
        if m.category == "bullion" and m.item_id in bullion_map:
            b = bullion_map[m.item_id]
            meta = {
                "batchNumber": b.batch_number,
                "metalType": b.metal_type,
                "purityPercentage": float(b.purity_percentage),
                "supplierName": b.supplier_name or "",
                "ratePerGram": float(b.rate_per_gram or 0),
                "voucherNumber": b.voucher_number or "",
            }
        elif m.category == "diamonds" and m.item_id in diamond_map:
            d = diamond_map[m.item_id]
            meta = {
                "lotNumber": d.lot_number,
                "classification": d.classification,
                "shape": d.shape,
                "sieveSize": d.sieve_size,
                "color": d.color,
                "clarity": d.clarity,
                "ratePerCarat": float(d.rate_per_carat or 0),
            }
        elif m.category == "jewellery" and m.item_id in jewel_map:
            j = jewel_map[m.item_id]
            meta = {
                "sku": j.sku,
                "tagNumber": j.tag_number,
                "title": j.title,
                "goldPurity": j.gold_purity,
                "hallmarkNumber": j.hallmark_number,
                "location": j.location,
                "status": j.status,
            }
        movements.append({
            "id": str(m.pk),
            "category": m.category,
            "itemId": m.item_id,
            "skuOrLot": m.sku_or_lot,
            "movementType": m.movement_type,
            "weightDelta": float(m.weight_delta),
            "caratsDelta": float(m.carats_delta),
            "referenceNumber": m.reference_number,
            "note": m.note,
            "createdAt": m.created_at.isoformat() if m.created_at else "",
            "itemInfo": meta,
        })

    ledger_qs = (
        PartyLedgerEntry.objects.active()
        .filter(Q(order_id=str(instance.pk)) | Q(description__icontains=ref))
        .order_by("entry_date", "id")
    )
    ledger_entries = [{
        "id": str(entry.pk),
        "voucherNo": entry.voucher_no,
        "entryDate": entry.entry_date,
        "createdAt": entry.created_at.isoformat() if entry.created_at else "",
        "partyName": entry.party_name,
        "partyType": entry.party_type,
        "category": entry.category,
        "transactionType": entry.transaction_type,
        "goldWeightGrams": float(entry.gold_weight_grams),
        "finishedWeightGrams": float(entry.finished_weight_grams),
        "scrapWeightGrams": float(entry.scrap_weight_grams),
        "goldLossGrams": float(entry.gold_loss_grams),
        "goldPurity": entry.gold_purity,
        "bhavRatePerGram": float(entry.bhav_rate_per_gram),
        "diamondCarats": float(entry.diamond_carats),
        "diamondPieces": int(entry.diamond_pieces),
        "amount": float(entry.amount),
        "makingAmount": float(entry.making_amount),
        "settingAmount": float(entry.setting_amount),
        "paymentMode": entry.payment_mode,
        "description": entry.description,
        "extra": entry.extra or {},
    } for entry in ledger_qs]

    stock_id = str(stock_data.get("stockId") or "")
    stock_obj = JewelleryStock.objects.active().filter(pk=int(stock_id)).first() if stock_id.isdigit() else None
    invoice_id = str(workflow.get("invoiceId") or "")
    invoice_obj = (
        TaxInvoice.objects.active().filter(pk=int(invoice_id)).first()
        if invoice_id.isdigit()
        else (TaxInvoice.objects.active().filter(order_number=ref).first())
    )

    return {
        "order": payload,
        "materialSources": material_sources(ref, diamonds_set_carats=factory_data.get("diamondCarats")),
        "costBreakdown": order_cost_breakdown(instance),
        "movements": movements,
        "ledgerEntries": ledger_entries,
        "jobCards": JobCardSerializer(JobCard.objects.active().filter(order=instance), many=True).data,
        "stockItem": {
            "id": str(stock_obj.pk),
            "sku": stock_obj.sku,
            "tagNumber": stock_obj.tag_number,
            "hallmarkNumber": stock_obj.hallmark_number,
            "location": stock_obj.location,
            "status": stock_obj.status,
            "costPrice": float(stock_obj.cost_price),
            "sellingPrice": float(stock_obj.selling_price),
        } if stock_obj else None,
        "invoice": {
            "id": str(invoice_obj.pk),
            "invoiceNumber": invoice_obj.invoice_number,
            "invoiceDate": invoice_obj.invoice_date,
            "status": invoice_obj.status,
            "totalAmount": float(invoice_obj.total_amount),
            "paidAmount": float(invoice_obj.paid_amount),
        } if invoice_obj else None,
    }


def _finite(value):
    """float() that rejects NaN/Infinity, which would corrupt decimal columns."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite number")
    return number


def _workflow_conflict(instance, workflow, action):
    """Return (message, extra) when `action` would repeat or skip a step, else None."""
    factory = workflow.get("factoryData") or workflow.get("factoryIssue") or {}
    issued = bool(factory.get("issuedAt")) or JobCard.objects.active().filter(order=instance).exists()
    if action == "issue-factory" and issued:
        return "Metal has already been issued to the factory for this order.", {}
    if action == "receive-factory":
        if not issued:
            return "Issue metal to the factory before receiving the finished piece.", {}
        if factory.get("receivedAt"):
            return "The finished piece has already been received from the factory.", {}
    if action == "inward-stock" and (workflow.get("stockData") or {}).get("stockId"):
        return "This order has already been inwarded to stock.", {}
    if action == "deliver" and (str(instance.status).upper() == "DELIVERED" or (workflow.get("deliveryData") or {}).get("deliveredAt")):
        return "This order has already been delivered.", {}
    if action == "generate-invoice" and workflow.get("invoiceId"):
        from billing.models import TaxInvoice
        from billing.serializers import TaxInvoiceSerializer
        existing = TaxInvoice.objects.active().filter(pk=workflow["invoiceId"]).first() if str(workflow["invoiceId"]).isdigit() else None
        if existing:
            return f"Invoice {existing.invoice_number} already exists for this order.", {"invoice": TaxInvoiceSerializer(existing).data}
    return None


class ERPOrdersView(ERPAPIView):
    erp_module = "orders"
    erp_permission_key = "ORDERS"
    action = ""

    def get(self, request, pk=None):
        queryset = ManufacturingOrder.objects.active()
        if pk:
            item = find_manufacturing_order(pk)
            if not item:
                return self.error("Order not found.", 404)
            if self.action == "history":
                return self.respond(_build_order_history(item))
            return self.respond(order_payload(item))
        rows = [order_payload(x) for x in queryset]
        return Response({"success": True, "count": len(rows), "orders": rows, "data": rows})

    def post(self, request, pk=None):
        if self.action:
            from inventory.services import InsufficientStock
            try:
                return self._workflow(request, pk, self.action)
            except InsufficientStock as exc:
                return self.error(str(exc), 409)
            except StockRuleError as exc:
                return self.error(str(exc), 400)
            except (ValueError, TypeError, ArithmeticError, AttributeError):
                return self.error("Invalid number or field in the request.", 400)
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
        # Lock the order so two clicks / two staff can't run the same step twice.
        instance = ManufacturingOrder.objects.select_for_update().get(pk=instance.pk)
        body = dict(request.data)
        workflow = dict(instance.workflow or {})
        now_ts = now_iso()

        blocked = _workflow_conflict(instance, workflow, action)
        if blocked:
            message, extra = blocked
            return self.error(message, 409, **extra)

        if action == "issue-factory":
            from inventory.models import BullionStock
            from inventory.services import issue_bullion, resolve_purity_percentage

            instance.status = "IN_FACTORY_PRODUCTION"
            raw_gold_wt = max(0.0, _finite(body.get("issuedGoldWeight") or 0))
            target_purity_label = body.get("purity") or instance.purity or "18K"
            bullion_batch_id = str(body.get("bullionBatchId") or "").strip()
            conversion_mode = str(body.get("purityConversionMode") or "DIRECT").strip().upper()
            dia_items = body.get("diamondItems") or []
            dia_cts = _finite(body.get("issuedDiamondCarats") or body.get("diamondCarats") or sum(_finite(i.get("carats") or 0) for i in dia_items))
            dia_pcs = int(_finite(body.get("issuedDiamondPieces") or body.get("diamondPieces") or sum(_finite(i.get("pieces") or 0) for i in dia_items)))

            gold_wt = Decimal(str(raw_gold_wt))
            vault_deduct_wt = gold_wt
            fine_gold_wt = gold_wt
            selected_batch = None
            if bullion_batch_id:
                selected_batch = (
                    BullionStock.objects.active().filter(pk=int(bullion_batch_id)).first()
                    if bullion_batch_id.isdigit()
                    else BullionStock.objects.active().filter(batch_number=bullion_batch_id).first()
                )

            target_pct = resolve_purity_percentage(target_purity_label, default="100")

            if gold_wt > 0:
                fine_gold_wt = (gold_wt * target_pct / Decimal("100")).quantize(Decimal("0.001"))
                if conversion_mode == "CONVERT_TO_BATCH" and selected_batch is not None:
                    batch_pct = Decimal(str(selected_batch.purity_percentage or 99.9))
                    if batch_pct > 0:
                        vault_deduct_wt = (fine_gold_wt * Decimal("100") / batch_pct).quantize(Decimal("0.001"))
                else:
                    conversion_mode = "DIRECT"

            karigar_name = body.get("karigarName") or "Workshop Karigar"
            karigar_id = str(body.get("karigarId") or "")
            workflow["factoryData"] = {
                **body,
                "issuedGoldWeight": raw_gold_wt,
                "deductedVaultGoldGrams": float(vault_deduct_wt),
                "fineGoldGrams": float(fine_gold_wt),
                "bullionBatchId": str(selected_batch.pk) if selected_batch else bullion_batch_id,
                "bullionBatchNumber": selected_batch.batch_number if selected_batch else "",
                "bullionBatchPurity": float(selected_batch.purity_percentage) if selected_batch else None,
                "purityConversionMode": conversion_mode,
                "issuedDiamondCarats": round(dia_cts, 3),
                "diamondCarats": round(dia_cts, 3),
                "issuedDiamondPieces": dia_pcs,
                "diamondPieces": dia_pcs,
                "issuedAt": now_ts,
            }
            if gold_wt > 0:
                issue_note = f"Issued to {karigar_name}"
                if conversion_mode == "CONVERT_TO_BATCH" and selected_batch is not None:
                    issue_note = (
                        f"Issued to {karigar_name} ({raw_gold_wt:.3f}g {target_purity_label} "
                        f"= {vault_deduct_wt:.3f}g {selected_batch.purity_percentage}%)"
                    )
                issue_bullion(
                    vault_deduct_wt,
                    reference_number=instance.order_number,
                    note=issue_note,
                    batch_id=bullion_batch_id or None,
                )
                ledger_extra = {
                    "vaultDeductedGrams": float(vault_deduct_wt),
                    "fineGoldGrams": float(fine_gold_wt),
                    "purityConversionMode": conversion_mode,
                }
                if selected_batch is not None:
                    ledger_extra["batchNumber"] = selected_batch.batch_number
                    ledger_extra["batchPurity"] = float(selected_batch.purity_percentage)
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-ISS"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=date.today().isoformat(),
                    category="GOLD_ISSUE",
                    transaction_type="DEBIT",
                    gold_weight_grams=gold_wt,
                    gold_purity=target_purity_label,
                    order_id=str(instance.pk),
                    design_number=instance.design_number,
                    description=(
                        f"Gold issued for {instance.order_number} "
                        f"({raw_gold_wt:.3f}g {target_purity_label} from {selected_batch.batch_number})"
                        if selected_batch is not None
                        else f"Gold issued for {instance.order_number}"
                    ),
                    extra=ledger_extra,
                )

            from inventory.services import issue_diamonds
            # Diamonds come out of a named lot, like gold out of the vault: a
            # shortage is refused (409) rather than silently ignored.
            priced_items = [i for i in dia_items if isinstance(i, dict)
                            and (_finite(i.get("carats") or 0) > 0 or _finite(i.get("pieces") or 0) > 0)]
            if dia_cts > 0 and not priced_items:
                raise StockRuleError("Choose the diamond lot for the diamonds being issued.")
            for item in priced_items:
                lot_id = str(item.get("lotId") or item.get("lotNumber") or "")
                cts = Decimal(str(round(max(0.0, _finite(item.get("carats") or 0)), 3)))
                pcs = max(0, int(_finite(item.get("pieces") or 0)))
                shape = str(item.get("shape") or "").strip()
                lot = issue_diamonds(lot_id, cts, pcs, reference_number=instance.order_number,
                                     note=f"Issued to {karigar_name}")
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

            cash_adv = Decimal(str(_finite(body.get("advanceCashPaid") or 0)))
            is_bhav_cut = bool(body.get("isBhavCut"))
            bhav_rate = Decimal(str(_finite(body.get("bhavRatePerGram") or 0)))
            bhav_grams = Decimal(str(_finite(body.get("bhavGoldGrams") or 0)))
            if is_bhav_cut and bhav_grams <= 0 and cash_adv > 0 and bhav_rate > 0:
                bhav_grams = Decimal(str(round(_finite(cash_adv) / _finite(bhav_rate), 3)))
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
            issued_wt = max(0.0, _finite(prev_factory.get("issuedGoldWeight") or 0))
            ret_wt = max(0.0, _finite(body.get("returnedGoldWeight") or 0))
            scrap_wt = max(0.0, _finite(body.get("returnedScrapWeight") or 0))
            ret_dia_cts = max(0.0, _finite(body.get("returnedDiamondCarats") or body.get("diamondCarats") or 0))
            ret_dia_pcs = max(0, int(_finite(body.get("returnedDiamondPieces") or body.get("diamondPieces") or 0)))
            # Material handed back unused goes back into stock: clean gold as a
            # usable batch, dust/scrap as a separate batch pending refining,
            # loose diamonds into the lot they came from.
            unused_wt = max(0.0, _finite(body.get("unusedGoldWeight") or 0))
            unused_dia = [i for i in (body.get("unusedDiamonds") or []) if isinstance(i, dict)]
            if ret_wt + scrap_wt + unused_wt > issued_wt * 1.1 + 0.001 and issued_wt > 0:
                raise StockRuleError("Finished, scrap and unused gold together exceed the gold issued.")
            loss_wt = max(0.0, round(issued_wt - ret_wt - scrap_wt - unused_wt, 3))
            karigar_name = prev_factory.get("karigarName") or "Workshop Karigar"
            karigar_id = str(prev_factory.get("karigarId") or "")
            from inventory.services import receive_bullion, resolve_purity_percentage, return_diamonds
            conversion_mode = str(prev_factory.get("purityConversionMode") or "DIRECT").upper()
            order_purity_label = prev_factory.get("purity") or instance.purity or ""
            default_return_pct = (
                resolve_purity_percentage(order_purity_label)
                if conversion_mode == "CONVERT_TO_BATCH" and order_purity_label
                else None
            )
            scrap_purity_pct = resolve_purity_percentage(
                body.get("scrapPurityPercentage") if body.get("scrapPurityPercentage") not in (None, "") else body.get("scrapPurity")
            ) or default_return_pct
            unused_purity_pct = resolve_purity_percentage(
                body.get("unusedGoldPurityPercentage") if body.get("unusedGoldPurityPercentage") not in (None, "") else body.get("unusedGoldPurity")
            ) or default_return_pct
            source = f"{karigar_name} ({instance.order_number})"
            scrap_batch = receive_bullion(
                scrap_wt, scrap=True, source=source, reference_number=instance.order_number,
                purity_percentage=scrap_purity_pct,
                note=f"Scrap from {karigar_name}" + (f" ({scrap_purity_pct}%)" if scrap_purity_pct else ""),
            )
            unused_batch = receive_bullion(
                unused_wt, scrap=False, source=source, reference_number=instance.order_number,
                purity_percentage=unused_purity_pct,
                note=f"Unused gold returned by {karigar_name}" + (f" ({unused_purity_pct}%)" if unused_purity_pct else ""),
            )
            unused_dia_cts = Decimal("0")
            unused_dia_pcs = 0
            for item in unused_dia:
                cts = Decimal(str(round(max(0.0, _finite(item.get("carats") or 0)), 3)))
                pcs = max(0, int(_finite(item.get("pieces") or 0)))
                if return_diamonds(item.get("lotId") or item.get("lotNumber"), cts, pcs,
                                   reference_number=instance.order_number,
                                   note=f"Unused diamonds returned by {karigar_name}"):
                    unused_dia_cts += cts
                    unused_dia_pcs += pcs
            workflow["factoryData"] = {
                **prev_factory, **body, "lossGrams": loss_wt, "receivedAt": now_ts,
                "scrapBatch": scrap_batch.batch_number if scrap_batch else "",
                "scrapPurityPercentage": float(scrap_batch.purity_percentage) if scrap_batch else (float(scrap_purity_pct) if scrap_purity_pct else None),
                "unusedGoldBatch": unused_batch.batch_number if unused_batch else "",
                "unusedGoldPurityPercentage": float(unused_batch.purity_percentage) if unused_batch else (float(unused_purity_pct) if unused_purity_pct else None),
                "unusedDiamondCarats": float(unused_dia_cts),
            }
            labour = _finite(body.get("goldMakingCharges") or 0) + _finite(body.get("diamondSettingCharges") or 0) + _finite(body.get("hallmarkFee") or 0)
            if ret_wt > 0 or scrap_wt > 0 or unused_wt > 0 or ret_dia_cts > 0 or unused_dia_cts > 0 or labour > 0:
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-RET"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=date.today().isoformat(),
                    category="GOLD_RETURN",
                    transaction_type="CREDIT",
                    gold_weight_grams=Decimal(str(round(ret_wt + scrap_wt + unused_wt, 3))),
                    gold_purity=order_purity_label or "18K",
                    finished_weight_grams=Decimal(str(round(ret_wt, 3))),
                    scrap_weight_grams=Decimal(str(round(scrap_wt, 3))),
                    gold_loss_grams=Decimal(str(loss_wt)),
                    diamond_carats=Decimal(str(round(ret_dia_cts, 3))) + unused_dia_cts,
                    diamond_pieces=ret_dia_pcs + unused_dia_pcs,
                    extra={
                        "unusedGoldGrams": unused_wt,
                        "unusedDiamondCarats": float(unused_dia_cts),
                        "diamondsSetCarats": round(ret_dia_cts, 3),
                        "scrapPurityPercentage": float(scrap_batch.purity_percentage) if scrap_batch else None,
                        "unusedGoldPurityPercentage": float(unused_batch.purity_percentage) if unused_batch else None,
                    },
                    amount=Decimal(str(round(labour, 2))),
                    making_amount=Decimal(str(round(_finite(body.get("goldMakingCharges") or 0), 2))),
                    setting_amount=Decimal(str(round(_finite(body.get("diamondSettingCharges") or 0), 2))),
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
            from inventory.services import material_sources
            # Which gold batches and diamond lots this piece was made from.
            materials = material_sources(instance.order_number,
                                         diamonds_set_carats=factory_data.get("diamondCarats"))
            stock = JewelleryStock.objects.create(
                sku=body.get("sku") or make_code("KW"),
                tag_number=body.get("tagNumber") or make_code("TAG"),
                title=instance.title or "Bespoke Jewellery",
                category=meta_specs.get("category") or (instance.metadata or {}).get("category") or "Rings",
                gold_purity=factory_data.get("purity") or instance.purity or "18K",
                gross_weight_grams=Decimal(str(_finite(factory_data.get("returnedGrossWeight") or meta_specs.get("grossWeightGrams") or 0))),
                net_weight_grams=Decimal(str(_finite(factory_data.get("returnedGoldWeight") or meta_specs.get("netWeightGrams") or 0))),
                diamond_carats=Decimal(str(_finite(factory_data.get("diamondCarats") or meta_specs.get("diamondCarats") or 0))),
                # Full cost of the piece: gold & diamonds at purchase rates + karigar labour + hallmark.
                cost_price=Decimal(str(order_cost_breakdown(instance, include_courier=False)["total"])),
                selling_price=Decimal(str(_finite(body.get("valuation") or instance.total_amount or 0))),
                hallmark_number=body.get("hallmarkNumber") or "",
                location=body.get("location") or "Showroom Safe Box A",
                status="IN_STOCK",
                extra={"materialSources": materials, "orderNumber": instance.order_number},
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
            from core.services.sequences import next_invoice_number
            from core.services.settings import get_settings_data

            settings_tax = (get_settings_data().get("tax") or {})
            gst_rate = _finite(settings_tax.get("gstRate") or 3.0)
            hsn_code = settings_tax.get("hsnCode") or "7113"
            meta = dict(instance.metadata or {})
            cust_meta = dict(meta.get("customer") or {})
            total_val = _finite(instance.total_amount or (meta.get("financials") or {}).get("totalAmount") or 0)
            paid_amt = _finite(instance.paid_amount or (meta.get("financials") or {}).get("advancePaid") or 0)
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
                invoice_number=next_invoice_number(),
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
            workflow["invoicedAt"] = now_ts
            instance.workflow = workflow
            instance.save()
            inv_data = TaxInvoiceSerializer(invoice).data
            return self.respond(order_payload(instance), "Tax invoice generated.", invoice=inv_data)
        elif action == "collect-payment":
            amount = _finite(body.get("amount", 0) or 0)
            if amount <= 0:
                return self.error("Payment amount must be greater than zero.")
            if _finite(instance.total_amount) > 0 and amount > _finite(instance.balance_due) + 0.005:
                return self.error(f"Payment exceeds the balance due (₹{_finite(instance.balance_due):,.2f}).")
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
            instance.paid_amount = Decimal(str(_finite(instance.paid_amount) + amount))
            instance.balance_due = Decimal(str(max(0.0, _finite(instance.total_amount) - _finite(instance.paid_amount) - _finite(instance.old_gold_adjustment))))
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
        from core.uploads import IMAGE, detect_extension, save_upload
        if detect_extension(image, {IMAGE}) is None:
            return self.error("Upload a JPEG, PNG, WebP or GIF image.")
        url = save_upload(image, "erp/orders/images", {IMAGE}, field="image")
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
