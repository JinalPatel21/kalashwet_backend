import math
from datetime import date
from decimal import Decimal
from django.db import transaction
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListAPIView, make_code, now_iso
from core.metals import metal_of_purity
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
    sync_order_advance,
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


def _stage_dates(raw_date, now_ts):
    """Return (YYYY-MM-DD, timestamp) from an explicit date or default to today/now_ts."""
    today_iso = date.today().isoformat()
    text = str(raw_date or "").strip()[:10]
    try:
        chosen = date.fromisoformat(text).isoformat()
    except ValueError:
        chosen = today_iso
    stage_ts = now_ts if chosen == today_iso else f"{chosen}T12:00:00"
    return chosen, stage_ts


def _workflow_conflict(instance, workflow, action):
    """Return (message, extra) when `action` would repeat or skip a step, else None."""
    factory = workflow.get("factoryData") or workflow.get("factoryIssue") or {}
    issued = bool(factory.get("issuedAt")) or JobCard.objects.active().filter(order=instance).exclude(status="BOOKED").exists()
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


def _compute_order_pure_gold(instance, workflow):
    """Return (pure_gold_grams, raw_net_grams, purity_label, purity_pct) for an order."""
    from inventory.services import resolve_purity_percentage

    factory_data = dict(workflow.get("factoryData") or workflow.get("factoryIssue") or {})
    meta = dict(instance.metadata or {})
    specs = dict(meta.get("specs") or {})
    purity_label = str(
        factory_data.get("returnedPurity")
        or specs.get("purity")
        or instance.purity
        or factory_data.get("purity")
        or "18K"
    )
    pct_dec = (
        resolve_purity_percentage(factory_data.get("returnedPurityPercentage"))
        if factory_data.get("returnedPurityPercentage") not in (None, "")
        else (
            resolve_purity_percentage(specs.get("purityPercentage"))
            if specs.get("purityPercentage") not in (None, "")
            else resolve_purity_percentage(purity_label, default="75")
        )
    )
    pct_val = float(pct_dec or Decimal("75"))
    raw_wt = _finite(
        factory_data.get("returnedGoldWeight")
        or specs.get("netWeightGrams")
        or factory_data.get("issuedGoldWeight")
        or 0
    )
    returned_fine = _finite(factory_data.get("returnedFineGrams") or 0)
    if returned_fine > 0:
        pure_wt = round(returned_fine, 3)
    elif raw_wt > 0:
        pure_wt = round(raw_wt * pct_val / 100.0, 3)
    else:
        pure_wt = round(_finite(factory_data.get("fineGoldGrams") or factory_data.get("issuedFineGrams") or 0), 3)
    return pure_wt, round(raw_wt, 3), purity_label, round(pct_val, 2)


def _post_order_gold_due(instance, workflow, body, now_ts, allow_existing_skip=False):
    """Create or update a CUSTOMER_GOLD_DUE ledger debit for an order."""
    from karigar.serializers import PartyLedgerEntrySerializer
    from karigar.services.parties import find_or_create_customer_party, record_party_action

    meta = dict(instance.metadata or {})
    cust_meta = dict(meta.get("customer") or {})
    auto_pure, raw_wt, purity_label, pct_val = _compute_order_pure_gold(instance, workflow)
    explicit_pure = body.get("pureGoldGrams")
    pure_wt = round(max(0.0, _finite(explicit_pure)), 3) if explicit_pure not in (None, "") else auto_pure
    if pure_wt <= 0:
        raise StockRuleError("Pure gold weight must be greater than zero.")

    party = find_or_create_customer_party(
        instance.customer_name or cust_meta.get("name") or "Customer",
        phone=instance.customer_phone or cust_meta.get("phone") or "",
        city=cust_meta.get("city") or "",
        address=cust_meta.get("address") or "",
    )
    entry_date = str(body.get("date") or date.today().isoformat())[:10]
    invoice_no = str(body.get("invoiceNumber") or workflow.get("invoiceNumber") or "").strip()
    desc = str(body.get("description") or "").strip() or (
        f"Pure gold (24K) due for {instance.order_number}"
        + (f" ({raw_wt:.3f}g {purity_label} @ {pct_val:.2f}%)" if raw_wt > 0 else "")
    )
    existing = PartyLedgerEntry.objects.active().filter(
        order_id=str(instance.pk),
        category="CUSTOMER_GOLD_DUE",
    ).first()
    if existing:
        if allow_existing_skip:
            voucher = PartyLedgerEntrySerializer(existing).data
        elif not body.get("updateExisting"):
            raise StockRuleError(
                f"Pure gold due ({float(existing.gold_weight_grams):.3f}g) is already recorded for order {instance.order_number}."
            )
        else:
            existing.party = party
            existing.party_name = party.name
            existing.entry_date = entry_date
            existing.gold_weight_grams = Decimal(str(pure_wt))
            existing.net_weight_grams = Decimal(str(raw_wt or pure_wt))
            existing.description = desc
            if "notes" in body:
                existing.notes = str(body.get("notes") or "")
            existing.extra = {
                **(existing.extra or {}),
                "pureGoldGrams": pure_wt,
                "sourcePurity": purity_label,
                "sourcePurityPercentage": pct_val,
                "sourceNetWeightGrams": raw_wt or pure_wt,
                "orderNumber": instance.order_number,
                **({"invoiceNumber": invoice_no} if invoice_no else {}),
            }
            existing.save()
            voucher = PartyLedgerEntrySerializer(existing).data
    else:
        voucher, err = record_party_action(
            party.pk,
            {
                "pureGoldGrams": pure_wt,
                "rawWeightGrams": raw_wt or pure_wt,
                "goldPurity": purity_label,
                "purityPercentage": pct_val,
                "date": entry_date,
                "orderId": str(instance.pk),
                "orderNumber": instance.order_number,
                "invoiceNumber": invoice_no,
                "designNumber": instance.design_number or "",
                "description": desc,
                "notes": str(body.get("notes") or ""),
            },
            "charge-customer-gold",
        )
        if err:
            raise StockRuleError(err)

    workflow["goldSettlement"] = {
        "mode": "PURE_GOLD_RETURN",
        "pureGoldGrams": pure_wt,
        "sourceNetWeightGrams": raw_wt,
        "sourcePurity": purity_label,
        "sourcePurityPercentage": pct_val,
        "voucherNo": voucher.get("voucherNo") or "",
        "ledgerEntryId": voucher.get("id") or "",
        "partyId": str(party.pk),
        "recordedDate": entry_date,
        "recordedAt": now_ts,
    }
    return voucher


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
        if self.action == "email-customer":
            # Send (or send again) the booking email: order number, advance and estimate.
            from .erp_emails import send_order_booked_email

            instance = find_manufacturing_order(pk)
            if not instance:
                return self.error("Order not found.", 404)
            sent, message = send_order_booked_email(instance)
            if not sent:
                return self.error(message, 400)
            return self.respond(order_payload(instance), message, emailSent=True)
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
        # Email the customer their order number, advance and estimate, unless the form said not to.
        email_note = ""
        email_sent = False
        if (request.data or {}).get("sendEmail", True) not in (False, "false", "0", 0):
            from .erp_emails import send_order_booked_email

            email_sent, email_note = send_order_booked_email(instance)
        payload = order_payload(instance)
        message = f"Order created. {email_note}".strip()
        return self.respond(payload, message, 201, order=payload, emailSent=email_sent)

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
        sync_order_advance(instance)  # a cancelled order's advance leaves the cashbook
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
        sync_order_advance(instance)  # its advance leaves the cashbook too
        return self.respond(message="Order deleted.")

    @staticmethod
    def _create_order_stock(instance, workflow, body, now_ts, returned_purity_label=None, ret_purity_pct=None):
        """Create a Showroom Finished Jewellery Stock entry & StockMovement from a QC-passed order."""
        from inventory.models import JewelleryStock, StockMovement
        from inventory.services import material_sources
        from orders.utils import build_invoice_items_from_order

        if (workflow.get("stockData") or {}).get("stockId"):
            return None
        instance.status = "IN_STOCK"
        factory_data = dict(workflow.get("factoryData") or {})
        meta = dict(instance.metadata or {})
        meta_specs = dict(meta.get("specs") or {})
        materials = material_sources(
            instance.order_number,
            diamonds_set_carats=factory_data.get("diamondCarats"),
        )
        stock_purity = (
            returned_purity_label
            or factory_data.get("returnedPurity")
            or meta_specs.get("purity")
            or instance.purity
            or factory_data.get("purity")
            or "18K"
        )
        tunch_val = (
            float(ret_purity_pct)
            if ret_purity_pct not in (None, "")
            else float(factory_data.get("returnedPurityPercentage") or meta_specs.get("purityPercentage") or 0)
        )
        built_items = build_invoice_items_from_order(instance)
        item_info = built_items[0] if built_items else {}
        cost_total = order_cost_breakdown(instance, include_courier=False)["total"]
        valuation = _finite(body.get("valuation") or instance.total_amount or item_info.get("totalAmount") or 0)
        order_image = meta.get("image") or meta.get("referenceImage") or item_info.get("image") or ""
        dia_pcs = int(_finite(factory_data.get("diamondPieces") or item_info.get("diamondPieces") or meta_specs.get("diamondPieces") or 0))
        cad_data = dict(workflow.get("cadData") or {})
        src_dia_rows = factory_data.get("diamondItems") or cad_data.get("diamondBreakdown") or []
        row_dia_types = [
            str(d.get("diamondType") or d.get("stoneType") or "").strip()
            for d in src_dia_rows
            if isinstance(d, dict) and str(d.get("diamondType") or d.get("stoneType") or "").strip()
            and str(d.get("diamondType") or d.get("stoneType") or "").strip().lower() != "diamond"
        ]
        resolved_stock_dia_type = (
            row_dia_types[0]
            if row_dia_types
            else (meta_specs.get("stonePreference") or "Diamond")
        )
        stock = JewelleryStock.objects.create(
            sku=body.get("sku") or make_code("JWL"),
            tag_number=body.get("tagNumber") or make_code("TAG"),
            title=instance.title or "Bespoke Jewellery",
            category=meta_specs.get("category") or meta.get("category") or "Rings",
            gold_purity=stock_purity,
            gross_weight_grams=Decimal(str(_finite(factory_data.get("returnedGrossWeight") or meta_specs.get("grossWeightGrams") or 0))),
            net_weight_grams=Decimal(str(_finite(factory_data.get("returnedGoldWeight") or meta_specs.get("netWeightGrams") or 0))),
            diamond_carats=Decimal(str(_finite(factory_data.get("diamondCarats") or meta_specs.get("diamondCarats") or 0))),
            diamond_pieces=dia_pcs,
            cost_price=Decimal(str(cost_total)),
            selling_price=Decimal(str(valuation)),
            hallmark_number=body.get("hallmarkNumber") or "",
            location=body.get("location") or "Main Safe Vault",
            status="IN_STOCK",
            extra={
                "materialSources": materials,
                "orderNumber": instance.order_number,
                "orderId": str(instance.pk),
                "customerName": instance.customer_name or "",
                "metal": metal_of_purity(stock_purity),
                "metalColor": meta_specs.get("color") or "Yellow Gold",
                "ringSize": meta_specs.get("ringSize") or "Standard",
                **({"tunch": tunch_val} if tunch_val > 0 else {}),
                **({"image": order_image} if order_image else {}),
                "goldValue": float(item_info.get("goldValue") or 0),
                "diamondValue": float(item_info.get("diamondValue") or 0),
                "makingCharges": float(item_info.get("makingCharges") or 0),
                "diamondType": resolved_stock_dia_type,
                **({"diamondBreakdown": src_dia_rows} if src_dia_rows else {}),
            },
        )
        StockMovement.objects.create(
            category="jewellery",
            item_id=str(stock.pk),
            sku_or_lot=stock.sku,
            movement_type="ORDER_INWARD",
            weight_delta=stock.net_weight_grams,
            carats_delta=stock.diamond_carats,
            reference_number=instance.order_number,
            note=f"QC Passed & inwarded from {instance.order_number}",
        )
        inward_date, inward_ts = _stage_dates(body.get("inwardDate") or body.get("date"), now_ts)
        workflow["stockData"] = {
            **body,
            "stockId": str(stock.pk),
            "sku": stock.sku,
            "tagNumber": stock.tag_number,
            "location": stock.location,
            "hallmarkNumber": stock.hallmark_number,
            "status": "IN_STOCK",
            "inwardDate": inward_date,
            "inwardAt": inward_ts,
        }
        return stock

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
            if body.get("purity"):
                instance.purity = str(target_purity_label)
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
            # Silver orders (purity 925, 999, ...) issue silver bars and go on the karigar's silver balance.
            order_metal = metal_of_purity(target_purity_label)
            metal_word = "Silver" if order_metal == "SILVER" else "Gold"

            batch_pct = Decimal(str(selected_batch.purity_percentage or 99.9)) if selected_batch is not None else target_pct
            if gold_wt > 0:
                if conversion_mode == "CONVERT_TO_BATCH" and selected_batch is not None and batch_pct > 0:
                    fine_gold_wt = (gold_wt * target_pct / Decimal("100")).quantize(Decimal("0.001"))
                    vault_deduct_wt = (fine_gold_wt * Decimal("100") / batch_pct).quantize(Decimal("0.001"))
                    issued_pct = target_pct
                else:
                    conversion_mode = "DIRECT"
                    issued_pct = batch_pct if selected_batch is not None else target_pct
                    fine_gold_wt = (gold_wt * issued_pct / Decimal("100")).quantize(Decimal("0.001"))
            else:
                issued_pct = target_pct

            karigar_name = body.get("karigarName") or "Workshop Karigar"
            karigar_id = str(body.get("karigarId") or "")
            issued_date, issued_ts = _stage_dates(body.get("issuedDate") or body.get("date"), now_ts)
            workflow["factoryData"] = {
                **body,
                "issuedGoldWeight": raw_gold_wt,
                "deductedVaultGoldGrams": float(vault_deduct_wt),
                "fineGoldGrams": float(fine_gold_wt),
                "issuedPurityPercentage": float(issued_pct),
                "bullionBatchId": str(selected_batch.pk) if selected_batch else bullion_batch_id,
                "bullionBatchNumber": selected_batch.batch_number if selected_batch else "",
                "bullionBatchPurity": float(selected_batch.purity_percentage) if selected_batch else None,
                "purityConversionMode": conversion_mode,
                "issuedDiamondCarats": round(dia_cts, 3),
                "diamondCarats": round(dia_cts, 3),
                "issuedDiamondPieces": dia_pcs,
                "diamondPieces": dia_pcs,
                "issuedDate": issued_date,
                "issuedAt": issued_ts,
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
                    metal=order_metal,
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
                    entry_date=issued_date,
                    category="GOLD_ISSUE",
                    transaction_type="DEBIT",
                    gold_weight_grams=gold_wt,
                    gold_purity=target_purity_label,
                    metal=order_metal,
                    order_id=str(instance.pk),
                    design_number=instance.design_number,
                    description=(
                        f"{metal_word} issued for {instance.order_number} "
                        f"({raw_gold_wt:.3f}g {target_purity_label} from {selected_batch.batch_number})"
                        if selected_batch is not None
                        else f"{metal_word} issued for {instance.order_number}"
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
                    entry_date=issued_date,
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
                    entry_date=issued_date,
                    category="BHAV_CUT" if is_bhav_cut else "ADVANCE_PAID",
                    transaction_type="DEBIT",
                    amount=cash_adv,
                    gold_weight_grams=bhav_grams if is_bhav_cut else Decimal("0"),
                    gold_purity=(body.get("bhavPurity") or body.get("purity") or instance.purity or "24K") if is_bhav_cut else "",
                    metal=metal_of_purity(body.get("bhavPurity") or body.get("purity") or instance.purity or "24K") if is_bhav_cut else "GOLD",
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
                issued_at=issued_ts,
            )
        elif action == "receive-factory":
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
            karigar_name = prev_factory.get("karigarName") or "Workshop Karigar"
            karigar_id = str(prev_factory.get("karigarId") or "")
            from inventory.services import issued_gold_profile, receive_bullion, resolve_purity_percentage, return_diamonds
            conversion_mode = str(prev_factory.get("purityConversionMode") or "DIRECT").upper()
            order_purity_label = prev_factory.get("purity") or instance.purity or ""
            order_purity_pct = resolve_purity_percentage(order_purity_label, default="100") if order_purity_label else Decimal("100")
            returned_purity_label = body.get("returnedPurity") or body.get("returnedGoldPurity") or order_purity_label
            ret_purity_pct = resolve_purity_percentage(
                body.get("returnedPurityPercentage") if body.get("returnedPurityPercentage") not in (None, "") else returned_purity_label,
                default=str(order_purity_pct),
            ) or order_purity_pct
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

            batch_issued_pct = _finite(prev_factory.get("issuedPurityPercentage") or prev_factory.get("bullionBatchPurity") or 0)
            if batch_issued_pct <= 0:
                profile_purity, _ = issued_gold_profile(instance.order_number)
                batch_issued_pct = float(profile_purity) if profile_purity else float(order_purity_pct)
            effective_issued_pct = float(order_purity_pct) if conversion_mode == "CONVERT_TO_BATCH" else batch_issued_pct
            issued_fine_wt = issued_wt * effective_issued_pct / 100.0
            scrap_eff_pct = float(scrap_purity_pct) if scrap_purity_pct else effective_issued_pct
            unused_eff_pct = float(unused_purity_pct) if unused_purity_pct else effective_issued_pct
            ret_fine_wt = ret_wt * float(ret_purity_pct) / 100.0
            scrap_fine_wt = scrap_wt * scrap_eff_pct / 100.0
            unused_fine_wt = unused_wt * unused_eff_pct / 100.0
            total_back_fine_wt = ret_fine_wt + scrap_fine_wt + unused_fine_wt
            same_purity = (
                abs(effective_issued_pct - float(ret_purity_pct)) <= 0.05
                and abs(effective_issued_pct - scrap_eff_pct) <= 0.05
                and abs(effective_issued_pct - unused_eff_pct) <= 0.05
            )
            if issued_wt > 0:
                if same_purity and ret_wt + scrap_wt + unused_wt > issued_wt * 1.1 + 0.001:
                    raise StockRuleError("Finished, scrap and unused gold together exceed the gold issued.")
                if not same_purity and total_back_fine_wt > issued_fine_wt * 1.1 + 0.001:
                    raise StockRuleError("Finished, scrap and unused fine metal together exceed the pure metal issued.")
            loss_wt = (
                max(0.0, round(issued_wt - ret_wt - scrap_wt - unused_wt, 3))
                if same_purity
                else max(0.0, round((issued_fine_wt - total_back_fine_wt) * 100.0 / effective_issued_pct, 3))
            )
            source = f"{karigar_name} ({instance.order_number})"
            order_metal = metal_of_purity(order_purity_label or instance.purity or "18K")
            scrap_batch = receive_bullion(
                scrap_wt, scrap=True, source=source, reference_number=instance.order_number,
                purity_percentage=scrap_purity_pct, metal=order_metal,
                note=f"Scrap from {karigar_name}" + (f" ({scrap_purity_pct}%)" if scrap_purity_pct else ""),
            )
            unused_batch = receive_bullion(
                unused_wt, scrap=False, source=source, reference_number=instance.order_number,
                purity_percentage=unused_purity_pct, metal=order_metal,
                note=f"Unused {'silver' if order_metal == 'SILVER' else 'gold'} returned by {karigar_name}" + (f" ({unused_purity_pct}%)" if unused_purity_pct else ""),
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
            received_date, received_ts = _stage_dates(body.get("receivedDate") or body.get("date"), now_ts)
            workflow["factoryData"] = {
                **prev_factory, **body, "lossGrams": loss_wt,
                "returnedPurity": returned_purity_label,
                "returnedPurityPercentage": float(ret_purity_pct),
                "issuedFineGrams": round(issued_fine_wt, 3),
                "returnedFineGrams": round(ret_fine_wt, 3),
                "fineLossGrams": max(0.0, round(issued_fine_wt - total_back_fine_wt, 3)),
                "receivedDate": received_date,
                "receivedAt": received_ts,
                "scrapBatch": scrap_batch.batch_number if scrap_batch else "",
                "scrapPurityPercentage": float(scrap_batch.purity_percentage) if scrap_batch else (float(scrap_purity_pct) if scrap_purity_pct else None),
                "unusedGoldBatch": unused_batch.batch_number if unused_batch else "",
                "unusedGoldPurityPercentage": float(unused_batch.purity_percentage) if unused_batch else (float(unused_purity_pct) if unused_purity_pct else None),
                "unusedDiamondCarats": float(unused_dia_cts),
            }
            labour = _finite(body.get("goldMakingCharges") or 0) + _finite(body.get("diamondSettingCharges") or 0) + _finite(body.get("hallmarkFee") or 0)
            if ret_wt > 0 or scrap_wt > 0 or unused_wt > 0 or ret_dia_cts > 0 or unused_dia_cts > 0 or labour > 0:
                ledger_metal = metal_of_purity(order_purity_label or instance.purity or "18K")
                ret_gross_wt = max(0.0, _finite(body.get("returnedGrossWeight") or 0))
                if ledger_metal == "SILVER" and ret_gross_wt > 0:
                    # Silver ledger settles on Gross Weight
                    ledger_finished_wt = round(ret_gross_wt, 3)
                    ledger_scrap_wt = round(scrap_wt, 3)
                    ledger_unused_wt = round(unused_wt, 3)
                    ledger_total_wt = round(ledger_finished_wt + ledger_scrap_wt + ledger_unused_wt, 3)
                else:
                    ledger_total_wt = round(ret_wt + scrap_wt + unused_wt, 3) if same_purity else round(total_back_fine_wt * 100.0 / effective_issued_pct, 3)
                    ledger_finished_wt = round(ret_wt, 3) if same_purity else round(ret_fine_wt * 100.0 / effective_issued_pct, 3)
                    ledger_scrap_wt = round(scrap_wt, 3) if same_purity else round(scrap_fine_wt * 100.0 / effective_issued_pct, 3)
                    ledger_unused_wt = unused_wt if same_purity else round(unused_fine_wt * 100.0 / effective_issued_pct, 3)
                PartyLedgerEntry.objects.create(
                    voucher_no=make_code("KAR-RET"),
                    party_id=int(karigar_id) if karigar_id.isdigit() else None,
                    party_name=karigar_name,
                    party_type="KARIGAR",
                    entry_date=received_date,
                    category="GOLD_RETURN",
                    transaction_type="CREDIT",
                    gold_weight_grams=Decimal(str(ledger_total_wt)),
                    gold_purity=order_purity_label or "18K",
                    metal=ledger_metal,
                    finished_weight_grams=Decimal(str(ledger_finished_wt)),
                    scrap_weight_grams=Decimal(str(ledger_scrap_wt)),
                    gold_loss_grams=Decimal(str(loss_wt)),
                    diamond_carats=Decimal(str(round(ret_dia_cts, 3))) + unused_dia_cts,
                    diamond_pieces=ret_dia_pcs + unused_dia_pcs,
                    extra={
                        "unusedGoldGrams": ledger_unused_wt,
                        "rawFinishedGrams": round(ret_wt, 3),
                        **({"rawGrossGrams": round(ret_gross_wt, 3), "silverBasis": "GROSS"} if ledger_metal == "SILVER" and ret_gross_wt > 0 else {}),
                        "rawScrapGrams": round(scrap_wt, 3),
                        "rawUnusedGrams": round(unused_wt, 3),
                        "finishedPurity": returned_purity_label,
                        "finishedPurityPercentage": float(ret_purity_pct),
                        "goldMakingRatePerGram": round(_finite(body.get("goldMakingRatePerGram") or 0), 2),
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
            instance.workflow = workflow
            # Auto-inward QC-passed finished jewellery directly into Showroom Stock Vault (unless skipped).
            if body.get("autoInward", True) is not False and ret_wt > 0:
                inward_payload = {
                    "location": body.get("location") or "Main Safe Vault",
                    "hallmarkNumber": body.get("hallmarkNumber") or "",
                    "inwardDate": received_date,
                    "sku": body.get("sku") or "",
                    "tagNumber": body.get("tagNumber") or "",
                    "valuation": body.get("valuation") or 0,
                    "notes": f"QC Passed & auto-inwarded from {karigar_name}",
                }
                self._create_order_stock(instance, workflow, inward_payload, now_ts, returned_purity_label, ret_purity_pct)
            else:
                instance.status = "FACTORY_RECEIVED"
            if instance.customer_phone or instance.customer_email:
                try:
                    from crm.services import dispatch_notification
                    dispatch_notification({
                        "channel": "WHATSAPP" if instance.customer_phone else "EMAIL",
                        "recipientName": instance.customer_name or "Valued Client",
                        "recipientContact": instance.customer_phone or instance.customer_email,
                        "triggerEvent": "ORDER_READY",
                        "reference": instance.order_number,
                        "messageBody": f"Namaste {instance.customer_name or 'Valued Client'}, your bespoke piece for order {instance.order_number} has passed QC and is ready in our showroom.",
                    })
                except Exception:
                    pass
        elif action == "inward-stock":
            self._create_order_stock(instance, workflow, body, now_ts)
        elif action == "deliver":
            instance.status = "DELIVERED"
            del_date, del_ts = _stage_dates(body.get("deliveryDate") or body.get("date"), now_ts)
            workflow["deliveryData"] = {**body, "deliveryDate": del_date, "deliveredAt": del_ts}
            stock_id = str((workflow.get("stockData") or {}).get("stockId") or "")
            if stock_id.isdigit():
                from inventory.models import JewelleryStock
                JewelleryStock.objects.active().filter(pk=int(stock_id)).update(status="SOLD")
        elif action == "ship":
            instance.status = "SHIPPED"
            workflow["shippingData"] = {**body, "shippedAt": now_ts}
        elif action == "generate-invoice":
            from billing import totals as T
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
            old_gold_adj = _finite(instance.old_gold_adjustment or 0)
            settled_amt = min(total_val, paid_amt + old_gold_adj) if total_val > 0 else paid_amt + old_gold_adj
            place_of_supply = str(body.get("placeOfSupply") or cust_meta.get("stateCode") or T.home_state_code())
            inter_state = T.is_inter_state({"placeOfSupply": place_of_supply, "supplyType": body.get("supplyType")}, T.home_state_code())
            split = T.split_inclusive_total(total_val, gst_rate, inter_state=inter_state) if total_val > 0 else {
                "taxable": Decimal("0"), "gst_rate": Decimal(str(gst_rate)), "gst": Decimal("0"),
                "cgst": Decimal("0"), "sgst": Decimal("0"), "igst": Decimal("0"), "inter_state": inter_state, "total": Decimal("0"),
            }
            taxable = float(split["taxable"])
            gst_amt = float(split["gst"])
            pure_gold_mode = (
                str(body.get("goldSettlementMode") or (workflow.get("goldSettlement") or {}).get("mode") or "").upper()
                == "PURE_GOLD_RETURN"
            )
            invoice_items = build_invoice_items_from_order(instance, taxable_total=taxable)
            if pure_gold_mode and total_val <= 0:
                invoice_items = [
                    {**it, "goldRatePerGram": 0, "goldValue": 0}
                    if isinstance(it, dict) else it
                    for it in invoice_items
                ]
            if total_val <= 0:
                # Order booked without a price: bill it from the actual weights and
                # rates (gold + diamonds + making, to the paisa) instead of saving a
                # ₹0 bill, and give the order the same price.
                result = T.compute_from_items(
                    {"items": invoice_items, "invoiceType": "TAX_INVOICE", "placeOfSupply": place_of_supply},
                    gst_rate, T.home_state_code(),
                )
                if result["total"] <= 0:
                    return self.error("This order has no price and no gold / diamond / making values. "
                                      "Enter the order price (or the weights and rates) before making the bill.", 400)
                line_totals = iter(result["line_totals"])
                invoice_items = [{**it, "totalAmount": float(next(line_totals))} for it in invoice_items]
                split = {**result, "gst_rate": result["gst_rate"]}
                taxable = float(result["taxable"])
                gst_amt = float(result["gst"])
                total_val = float(result["total"])
                instance.total_amount = Decimal(str(total_val))
                settled_amt = min(total_val, paid_amt + old_gold_adj)
                instance.balance_due = max(Decimal("0"), Decimal(str(total_val)) - Decimal(str(paid_amt)) - Decimal(str(old_gold_adj)))
                meta["financials"] = {**(meta.get("financials") or {}), "totalAmount": total_val,
                                      "pricedAtBilling": True}
                instance.metadata = meta
            pay_status = "PAID" if total_val > 0 and settled_amt >= total_val - 0.005 else ("PARTIAL" if settled_amt > 0 else "UNPAID")
            invoice_date_str = str(body.get("invoiceDate") or body.get("date") or date.today().isoformat())[:10]

            customer_obj = {
                "name": instance.customer_name or cust_meta.get("name") or "",
                "phone": instance.customer_phone or cust_meta.get("phone") or "",
                "email": instance.customer_email or cust_meta.get("email") or "",
                "city": cust_meta.get("city") or "",
                "address": cust_meta.get("address") or cust_meta.get("city") or "",
                "gstin": cust_meta.get("gstin") or "URP",
                "stateCode": place_of_supply,
                "partyType": "B2B" if cust_meta.get("gstin") and cust_meta.get("gstin") != "URP" else "B2C",
            }
            inv_meta = T.apply_tax_metadata({
                "invoiceType": "TAX_INVOICE",
                "hsnCode": hsn_code,
                "placeOfSupply": place_of_supply,
                "customer": customer_obj,
                "orderSpecs": meta.get("specs") or {},
                **({"oldGoldApplied": old_gold_adj, "linkedCreditTotal": old_gold_adj} if old_gold_adj > 0 else {}),
                "balanceDue": round(max(0.0, total_val - settled_amt), 2),
            }, split)

            requested_no = str(body.get("invoiceNumber") or body.get("billNo") or "").strip()
            if requested_no and ManufacturingOrder.objects.filter(order_number__iexact=requested_no).exists():
                requested_no = ""  # an order number is never a bill number
            if requested_no:
                if TaxInvoice.objects.filter(invoice_number__iexact=requested_no).exists():
                    return self.error(f"Invoice number '{requested_no}' already exists.", 400)
                chosen_invoice_no = requested_no
            else:
                # The GST bill takes the next bill number in its own series (not the order number).
                chosen_invoice_no = next_invoice_number()

            invoice = TaxInvoice.objects.create(
                invoice_number=chosen_invoice_no,
                invoice_date=invoice_date_str,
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
                paid_amount=Decimal(str(settled_amt)),
                metadata=inv_meta,
            )
            stock_id = str((workflow.get("stockData") or {}).get("stockId") or "")
            if stock_id.isdigit() and not any(str((ln or {}).get("stockId") or "") == stock_id for ln in invoice.items or []):
                # The order's showroom piece goes on the bill so it is sold with it.
                lines = list(invoice.items or [])
                if lines:
                    lines[0] = {**lines[0], "stockId": stock_id}
                    invoice.items = lines
                    invoice.save(update_fields=["items", "updated_at"])
            if stock_id.isdigit():
                from billing import posting

                # Same as any bill: piece SOLD with a SALE stock movement; refused if
                # it was already sold on another bill.
                posting.sync_sold_stock(invoice)
            instance.status = "COMPLETED_INVOICED"
            workflow["invoiceId"] = str(invoice.pk)
            workflow["invoiceNumber"] = invoice.invoice_number
            workflow["invoicedAt"] = now_ts
            if pure_gold_mode:
                _post_order_gold_due(
                    instance,
                    workflow,
                    {
                        **body,
                        "date": invoice_date_str,
                        "invoiceNumber": invoice.invoice_number,
                    },
                    now_ts,
                    allow_existing_skip=True,
                )
            instance.workflow = workflow
            instance.save()
            inv_data = TaxInvoiceSerializer(invoice).data
            return self.respond(order_payload(instance), "Tax invoice generated.", invoice=inv_data)
        elif action == "record-gold-due":
            voucher = _post_order_gold_due(instance, workflow, body, now_ts)
            instance.workflow = workflow
            instance.save(update_fields=["workflow", "updated_at"])
            return self.respond(
                order_payload(instance),
                f"Pure gold due ({workflow['goldSettlement']['pureGoldGrams']:.3f}g 24K) recorded in customer ledger.",
                voucher=voucher,
            )
        elif action == "collect-payment":
            from accounting.models import PartnerTransaction
            from orders.utils import _resolve_partner_name

            amount = _finite(body.get("amount", 0) or 0)
            if amount <= 0:
                return self.error("Payment amount must be greater than zero.")
            if _finite(instance.total_amount) > 0 and amount > _finite(instance.balance_due) + 0.005:
                return self.error(f"Payment exceeds the balance due (₹{_finite(instance.balance_due):,.2f}).")
            mode = body.get("paymentMode") or body.get("mode", "Cash")
            is_cash = "cash" in str(mode).lower()
            bank_account = "" if is_cash else str(body.get("bankAccount") or "").strip()
            partner_id, partner_name = _resolve_partner_name(body.get("partnerId"))
            pay_date = str(body.get("date") or date.today().isoformat())[:10]
            pay_id = make_code("pay")
            payments = list(instance.payments or [])
            payments.append({
                "id": pay_id,
                "amount": amount,
                "date": pay_date,
                "mode": mode,
                "reference": body.get("paymentRef") or body.get("reference"),
                **({"partnerId": partner_id, "partnerName": partner_name} if partner_id else {}),
                **({"bankAccount": bank_account} if bank_account else {}),
            })
            instance.payments = payments
            instance.paid_amount = Decimal(str(_finite(instance.paid_amount) + amount))
            instance.balance_due = Decimal(str(max(0.0, _finite(instance.total_amount) - _finite(instance.paid_amount) - _finite(instance.old_gold_adjustment))))
            bank_suffix = f" ({bank_account})" if bank_account else ""
            dest_suffix = f" [via {partner_name}{bank_suffix}]" if partner_name else (f" [{bank_account}]" if bank_account else "")
            PartyLedgerEntry.objects.create(
                voucher_no=make_code("LED"),
                entry_date=pay_date,
                transaction_type="CREDIT",
                amount=Decimal(str(amount)),
                category="ORDER_PAYMENT",
                party_name=instance.customer_name or "Customer",
                party_type="CUSTOMER",
                description=f"Payment collected for {instance.order_number}{dest_suffix}",
                order_id=str(instance.pk),
                payment_mode=mode,
                extra={
                    "bankAccount": bank_account,
                    "receivedByPartner": partner_id,
                    "receivedByName": partner_name or "Office / Shop",
                },
            )
            if partner_id:
                PartnerTransaction.objects.create(
                    partner_id=partner_id,
                    partner_name=partner_name,
                    tx_type="PERSONAL_COLLECTION",
                    amount=Decimal(str(amount)),
                    tx_date=pay_date,
                    status="HELD",
                    description=f"Order payment for #{instance.order_number} ({instance.customer_name or 'Customer'})",
                    extra={
                        "orderPaymentId": pay_id,
                        "orderNumber": instance.order_number,
                        "paymentMode": mode,
                        "bankAccount": bank_account,
                        "clientName": instance.customer_name or "Customer",
                    },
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
