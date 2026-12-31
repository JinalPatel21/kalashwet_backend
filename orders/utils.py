from datetime import date
from decimal import Decimal
from django.db import transaction
from core.base import make_code, now_iso
from orders.models import JobCard, ManufacturingOrder


def _num(val):
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0


def order_payload(instance):
    row = dict(instance.metadata or {})
    workflow = dict(instance.workflow or {})
    if "factoryData" not in workflow and isinstance(workflow.get("factoryIssue"), dict):
        workflow["factoryData"] = dict(workflow["factoryIssue"])
    if isinstance(workflow.get("factoryReceipt"), dict) and isinstance(workflow.get("factoryData"), dict):
        workflow["factoryData"] = {**workflow["factoryData"], **workflow["factoryReceipt"]}
    if "stockData" not in workflow and isinstance(workflow.get("stockInward"), dict):
        workflow["stockData"] = dict(workflow["stockInward"])

    existing_customer = row.get("customer") if isinstance(row.get("customer"), dict) else {}
    customer = {
        "name": instance.customer_name,
        "phone": instance.customer_phone,
        "email": instance.customer_email,
        **existing_customer,
    }
    row.update({
        "id": str(instance.pk),
        "orderNumber": instance.order_number,
        "status": instance.status,
        "date": instance.order_date or instance.created_at.date().isoformat(),
        "customerName": instance.customer_name,
        "customerPhone": instance.customer_phone,
        "customerEmail": instance.customer_email,
        "customer": customer,
        "designNumber": instance.design_number,
        "title": instance.title,
        "purity": instance.purity,
        "subtotal": float(instance.subtotal),
        "discount": float(instance.discount),
        "totalAmount": float(instance.total_amount),
        "total": float(instance.total_amount),
        "paidAmount": float(instance.paid_amount),
        "balanceDue": float(instance.balance_due),
        "oldGoldAdjustment": float(instance.old_gold_adjustment),
        "costAmount": float(instance.cost_amount),
        "items": instance.items or [],
        "payments": instance.payments or [],
        **workflow,
        "createdAt": row.get("createdAt") or instance.created_at.isoformat(),
        "updatedAt": instance.updated_at.isoformat(),
    })
    return row


def find_manufacturing_order(lookup):
    qs = ManufacturingOrder.objects.active()
    if str(lookup).isdigit():
        obj = qs.filter(pk=int(lookup)).first()
        if obj:
            return obj
    return qs.filter(order_number=str(lookup)).first()


def save_manufacturing_order(data, instance=None):
    row = dict(data)
    explicit_no = str(row.get("orderNumber") or row.get("orderRef") or "").strip()
    order_number = explicit_no or (instance.order_number if instance else make_code("ORD"))
    if explicit_no and instance is None:
        from core.services.sequences import note_used_code
        note_used_code(explicit_no)
    total = _num(
        row.get(
            "totalAmount",
            row.get(
                "total",
                row.get(
                    "finalAmount",
                    (row.get("financials") or {}).get("totalAmount")
                    or (row.get("pricing") or {}).get("grandTotal")
                    or (instance.total_amount if instance else 0),
                ),
            ),
        )
    )
    paid = _num(
        row.get(
            "paidAmount",
            row.get(
                "advancePaid",
                (row.get("financials") or {}).get("advancePaid")
                or (row.get("pricing") or {}).get("advancePaid")
                or (instance.paid_amount if instance else 0),
            ),
        )
    )
    fin_advance = (row.get("financials") or {}).get("advancePaid") if isinstance(row.get("financials"), dict) else None
    if "paidAmount" not in row and "advancePaid" not in row and fin_advance not in (None, ""):
        # financials.advancePaid is the booking advance only: payments collected
        # later (Collect Payment) stay paid when the order is edited.
        later_payments = row.get("payments") if isinstance(row.get("payments"), list) else (instance.payments if instance else [])
        paid = _num(fin_advance) + sum(_num((p or {}).get("amount")) for p in later_payments or [] if isinstance(p, dict))
    old_gold = _num(row.get("oldGoldAdjustment", instance.old_gold_adjustment if instance else 0))
    balance_due = _num(row.get("balanceDue", max(0.0, total - paid - old_gold)))

    customer = row.get("customer") if isinstance(row.get("customer"), dict) else {}
    workflow_keys = (
        "cadData", "factoryData", "stockData", "deliveryData", "shippingData", "invoiceId", "invoiceNumber",
        "factoryIssue", "factoryReceipt", "stockInward", "shipment", "deliveredAt", "goldSettlement",
    )
    workflow = dict(instance.workflow or {}) if instance else {}
    for k in workflow_keys:
        if k in row:
            workflow[k] = row[k]

    typed_keys = {
        "id", "orderNumber", "orderRef", "status", "date", "customerName", "customerPhone",
        "customerEmail", "designNumber", "title", "purity", "subtotal", "discount",
        "totalAmount", "total", "paidAmount", "balanceDue", "oldGoldAdjustment",
        "costAmount", "items", "payments", "createdAt", "updatedAt", *workflow_keys,
    }
    metadata = dict(instance.metadata or {}) if instance else {}
    metadata.update({k: v for k, v in row.items() if k not in typed_keys})

    specs = row.get("specs") if isinstance(row.get("specs"), dict) else {}
    fields = {
        "order_number": order_number,
        "status": str(row.get("status") or (instance.status if instance else "BOOKED")),
        "order_date": str(row.get("date") or (instance.order_date if instance else date.today().isoformat()))[:20],
        "customer_name": str(row.get("customerName") or customer.get("name") or (instance.customer_name if instance else "")),
        "customer_phone": str(row.get("customerPhone") or customer.get("phone") or (instance.customer_phone if instance else "")),
        "customer_email": str(row.get("customerEmail") or customer.get("email") or (instance.customer_email if instance else "")),
        "design_number": str(row.get("designNumber") or (instance.design_number if instance else "")),
        "title": str(row.get("title") or (instance.title if instance else "")),
        "purity": str(row.get("purity") or specs.get("purity") or (instance.purity if instance else "18K")),
        "subtotal": Decimal(str(_num(row.get("subtotal", instance.subtotal if instance else 0)))),
        "discount": Decimal(str(_num(row.get("discount", instance.discount if instance else 0)))),
        "total_amount": Decimal(str(total)),
        "paid_amount": Decimal(str(paid)),
        "balance_due": Decimal(str(balance_due)),
        "old_gold_adjustment": Decimal(str(old_gold)),
        "cost_amount": Decimal(str(_num(row.get("costAmount", row.get("costOfGoods", instance.cost_amount if instance else 0))))),
        "items": row.get("items") if isinstance(row.get("items"), list) else (instance.items if instance else []),
        "payments": row.get("payments") if isinstance(row.get("payments"), list) else (instance.payments if instance else []),
        "workflow": workflow,
        "metadata": metadata,
    }
    if instance is None:
        order = ManufacturingOrder.objects.create(**fields)
    else:
        for k, v in fields.items():
            setattr(instance, k, v)
        instance.save()
        order = instance
    sync_order_advance(order)
    sync_cad_designer_ledger(order)
    return order


ADVANCE_CATEGORY = "ORDER_ADVANCE"


def advance_amount(order):
    """Advance taken when the order was booked (or edited): what was paid,
    less payments collected later (those have their own ORDER_PAYMENT entry)."""
    later = sum(_num((p or {}).get("amount")) for p in (order.payments or []) if isinstance(p, dict))
    return max(0.0, round(_num(order.paid_amount) - later, 2))


def _resolve_partner_name(partner_id):
    pid = str(partner_id or "").strip()
    if not pid or pid.upper() == "OFFICE":
        return "", ""
    try:
        from accounting.services.partners import get_partner_config_dict
        cfg = get_partner_config_dict()
        for val in cfg.values():
            if isinstance(val, dict) and str(val.get("id") or "") == pid:
                return pid, str(val.get("name") or pid)
    except Exception:
        pass
    return pid, pid


def sync_order_advance(order):
    """Keep one cashbook/khata receipt (ORDER_ADVANCE, CREDIT) for the order's
    booking advance, and sync any partner collection when received into a partner account."""
    from accounting.models import PartnerTransaction
    from karigar.models import PartyLedgerEntry

    meta = order.metadata or {}
    fin = meta.get("financials") if isinstance(meta.get("financials"), dict) else {}
    amount = advance_amount(order) if order.is_active and order.status != "CANCELLED" else 0.0
    rows = list(PartyLedgerEntry.objects.active().filter(order_id=str(order.pk), category=ADVANCE_CATEGORY))
    partner_txs = list(PartnerTransaction.objects.active().filter(extra__orderAdvanceId=str(order.pk)))

    if amount <= 0:
        for row in rows:
            row.is_active = False
            row.save(update_fields=["is_active", "updated_at"])
        for ptx in partner_txs:
            ptx.is_active = False
            ptx.save(update_fields=["is_active", "updated_at"])
        return None

    mode = str(fin.get("advancePaymentMode") or meta.get("paymentMode") or meta.get("advancePaymentMode")
               or (rows[0].payment_mode if rows else "") or "Cash")
    is_cash = "cash" in mode.lower()
    raw_partner = next(
        (v for v in (fin.get("advancePartnerId"), fin.get("partnerId"), meta.get("advancePartnerId"), meta.get("partnerId")) if v is not None),
        None,
    )
    if raw_partner is None and rows:
        raw_partner = (rows[0].extra or {}).get("receivedByPartner") or ""
    partner_id, partner_name = _resolve_partner_name(raw_partner)

    raw_bank = "" if is_cash else next(
        (v for v in (fin.get("advanceBankAccount"), fin.get("bankAccount"), meta.get("advanceBankAccount"), meta.get("bankAccount")) if v is not None),
        (rows[0].extra or {}).get("bankAccount") if rows else "",
    )
    bank_account = str(raw_bank or "").strip()
    entry_date = str(order.order_date or date.today().isoformat())[:10]

    # Sync PartnerTransaction when received by a partner instead of Office/Shop
    if partner_id:
        for extra_ptx in partner_txs[1:]:
            extra_ptx.is_active = False
            extra_ptx.save(update_fields=["is_active", "updated_at"])
        ptx = partner_txs[0] if partner_txs else None
        ptx_extra = {
            "orderAdvanceId": str(order.pk),
            "orderNumber": order.order_number,
            "paymentMode": mode,
            "bankAccount": bank_account,
            "clientName": order.customer_name or "Customer",
        }
        ptx_desc = f"Advance for Order #{order.order_number} ({order.customer_name or 'Customer'})"
        if ptx is None:
            PartnerTransaction.objects.create(
                partner_id=partner_id,
                partner_name=partner_name,
                tx_type="PERSONAL_COLLECTION",
                amount=Decimal(str(amount)),
                tx_date=entry_date,
                status="HELD",
                description=ptx_desc,
                extra=ptx_extra,
            )
        else:
            ptx.partner_id = partner_id
            ptx.partner_name = partner_name
            ptx.amount = Decimal(str(amount))
            ptx.tx_date = entry_date
            ptx.description = ptx_desc
            ptx.extra = {**(ptx.extra or {}), **ptx_extra}
            ptx.save()
    else:
        for ptx in partner_txs:
            ptx.is_active = False
            ptx.save(update_fields=["is_active", "updated_at"])

    bank_suffix = f" ({bank_account})" if bank_account else ""
    dest_suffix = f" [via {partner_name}{bank_suffix}]" if partner_name else (f" [{bank_account}]" if bank_account else "")
    values = {
        "entry_date": entry_date,
        "transaction_type": "CREDIT",
        "amount": Decimal(str(amount)),
        "party_name": order.customer_name or "Customer",
        "party_type": "CUSTOMER",
        "description": f"Advance received for order {order.order_number}{dest_suffix}",
        "payment_mode": mode,
        "extra": {
            "bankAccount": bank_account,
            "receivedByPartner": partner_id,
            "receivedByName": partner_name or "Office / Shop",
        },
    }
    row = rows[0] if rows else None
    for extra in rows[1:]:
        extra.is_active = False
        extra.save(update_fields=["is_active", "updated_at"])
    if row is None:
        return PartyLedgerEntry.objects.create(voucher_no=make_code("ADV"), category=ADVANCE_CATEGORY,
                                               order_id=str(order.pk), **values)
    if any(getattr(row, k) != v for k, v in values.items()):
        for k, v in values.items():
            setattr(row, k, v)
        row.save()
    return row


def sync_cad_designer_ledger(order):
    """Create/update one CAD_COMPLETED ledger row on the CAD Designer's khata
    whenever an order's CAD is marked CAD_READY. Keeps custody weights/carats at 0
    so metal/diamond balances are never polluted."""
    from core.metals import metal_of_purity
    from karigar.models import PartyAccount, PartyLedgerEntry

    wf = order.workflow if isinstance(order.workflow, dict) else {}
    cad = wf.get("cadData") if isinstance(wf.get("cadData"), dict) else {}
    is_ready = order.is_active and order.status != "CANCELLED" and str(cad.get("status") or "").upper() == "CAD_READY"
    existing = list(PartyLedgerEntry.objects.active().filter(order_id=str(order.pk), category="CAD_COMPLETED"))

    if not is_ready:
        for row in existing:
            row.is_active = False
            row.save(update_fields=["is_active", "updated_at"])
        return

    designer_id = str(cad.get("designerId") or "").strip()
    designer_name = str(cad.get("designerName") or "").strip()
    party = None
    if designer_id.isdigit():
        party = PartyAccount.objects.active().filter(pk=int(designer_id)).first()
    if party is None and designer_name:
        party = PartyAccount.objects.active().filter(name__iexact=designer_name).first()
    if party is not None:
        designer_name = party.name
    if not designer_name:
        designer_name = "CAD Designer"

    meta = order.metadata if isinstance(order.metadata, dict) else {}
    specs = meta.get("specs") if isinstance(meta.get("specs"), dict) else {}
    category_lbl = str(specs.get("category") or meta.get("category") or "").strip()
    design_no = str(order.design_number or "").strip()
    gross = _num(cad.get("cadGrossWeight"))
    net = _num(cad.get("cadNetWeight"))
    dia_pcs = int(_num(cad.get("totalDiamondPieces")))
    dia_cts = round(_num(cad.get("totalDiamondCarats")), 3)
    entry_date = str(cad.get("completedAt") or order.order_date or date.today().isoformat())[:10]
    cad_image = str(cad.get("cadImage") or "").strip()
    ref_image = str(cad.get("referenceImage") or meta.get("referenceImage") or "").strip()
    main_image = cad_image or ref_image or str(meta.get("image") or "").strip()

    parts = [f"CAD completed for {design_no or order.order_number}" + (f" ({order.order_number})" if design_no else "")]
    if category_lbl:
        parts.append(category_lbl)
    if order.purity:
        parts.append(order.purity)
    if gross > 0 or net > 0:
        parts.append(f"Gross {gross:.3f}g / Net {net:.3f}g")
    if dia_pcs > 0 or dia_cts > 0:
        parts.append(f"{dia_pcs} pcs ({dia_cts:.3f} ct)")
    desc = " · ".join(parts)[:300]

    voucher_no = f"CAD-{order.order_number}"[:60]
    row_extra = {
        "orderNumber": order.order_number,
        "cadGrossWeight": gross,
        "cadNetWeight": net,
        "cadDiamondPieces": dia_pcs,
        "cadDiamondCarats": dia_cts,
        "categoryLabel": category_lbl,
        "cadImage": cad_image,
        "referenceImage": ref_image,
        "image": main_image,
    }
    defaults = {
        "party_id": party.pk if party else None,
        "party_name": designer_name,
        "party_type": (party.party_type if party else "STAFF"),
        "entry_date": entry_date,
        "category": "CAD_COMPLETED",
        "transaction_type": "CREDIT",
        "amount": Decimal("0.00"),
        "gold_weight_grams": Decimal("0.000"),
        "net_weight_grams": Decimal(str(round(net, 3))),
        "diamond_carats": Decimal("0.000"),
        "diamond_pieces": 0,
        "gold_purity": order.purity or "",
        "metal": metal_of_purity(order.purity or "18K"),
        "order_id": str(order.pk),
        "design_number": design_no,
        "description": desc,
        "notes": str(cad.get("notes") or "")[:300],
        "extra": row_extra,
        "is_active": True,
    }
    if existing:
        row = existing[0]
        for k, v in defaults.items():
            setattr(row, k, v)
        row.voucher_no = voucher_no
        row.save()
        for dup in existing[1:]:
            dup.is_active = False
            dup.save(update_fields=["is_active", "updated_at"])
        return row
    return PartyLedgerEntry.objects.create(voucher_no=voucher_no, **defaults)


@transaction.atomic
def update_job_card_stage(identifier, payload):
    qs = JobCard.objects.active().select_for_update()
    job = qs.filter(pk=int(identifier)).first() if str(identifier).isdigit() else None
    if not job:
        job = qs.filter(job_card_number=str(identifier)).first()
    if job is None:
        return None

    stages = list(job.stages or [])
    raw_index = payload.get("stageIndex")
    if raw_index is not None and str(raw_index).isdigit():
        index = int(raw_index)
        if 0 <= index < len(stages):
            stage = dict(stages[index])
            fields = {
                "stageStatus": "status",
                "karigarName": "karigarName",
                "metalIssued": "issuedGoldWeight",
                "metalReturned": "returnedGoldWeight",
                "scrapWeight": "scrapWeight",
            }
            for source, target in fields.items():
                if source in payload:
                    stage[target] = payload[source]
            stages[index] = stage
            if payload.get("stageStatus") == "COMPLETED" and index + 1 < len(stages):
                job.current_stage_index = index + 1
                next_stage = dict(stages[index + 1])
                next_stage["status"] = "IN_PROGRESS"
                stages[index + 1] = next_stage
    job.stages = stages
    job.save(update_fields=["stages", "current_stage_index", "updated_at"])
    return job


def _purity_rate(purity, rates):
    from core.metals import SILVER, metal_of_purity, silver_purity_rates

    if metal_of_purity(purity) == SILVER:
        # Silver purity from the masters (925, 999, ...): silver rate, never a gold karat.
        return _num(silver_purity_rates(rates or {}).get(str(purity or "").strip().upper()))
    code = str(purity or "18K").upper()
    for token, key, factor in (
        ("24", "gold24k", 0.999),
        ("22", "gold22k", 0.916),
        ("18", "gold18k", 0.750),
        ("14", "gold14k", 0.585),
        ("10", "gold10k", 0.417),
        ("9", "gold9k", 0.375),
    ):
        if token in code:
            direct = _num((rates or {}).get(key))
            if direct > 0:
                return direct
            base24 = _num((rates or {}).get("gold24k"))
            return round(base24 * factor) if base24 > 0 else 0.0
    return _num((rates or {}).get("gold18k")) or round(_num((rates or {}).get("gold24k")) * 0.75)


def build_invoice_items_from_order(instance, taxable_total=0.0):
    from core.services.rates import get_rates_dict
    from core.services.settings import get_settings_data

    rates = get_rates_dict()
    settings_data = get_settings_data()
    pricing_defaults = settings_data.get("pricing") or {}
    hsn_default = (settings_data.get("tax") or {}).get("hsnCode") or "7113"

    meta = dict(instance.metadata or {})
    specs = dict(meta.get("specs") or {})
    workflow = dict(instance.workflow or {})
    factory_data = dict(workflow.get("factoryData") or workflow.get("factoryIssue") or {})
    stock_data = dict(workflow.get("stockData") or workflow.get("stockInward") or {})

    raw_items = list(instance.items or []) or [{}]
    enriched = []
    for idx, src in enumerate(raw_items):
        it = dict(src or {})
        purity = (
            it.get("goldPurity")
            or it.get("purity")
            or factory_data.get("returnedPurity")
            or specs.get("purity")
            or instance.purity
            or factory_data.get("purity")
            or "18K"
        )
        ret_touch = _num(
            it.get("tunch")
            or it.get("purityPercentage")
            or factory_data.get("returnedPurityPercentage")
            or specs.get("purityPercentage")
        )
        net_wt = _num(it.get("netWeightGrams") or factory_data.get("returnedGoldWeight") or specs.get("netWeightGrams"))
        gross_wt = _num(it.get("grossWeightGrams") or factory_data.get("returnedGrossWeight") or specs.get("grossWeightGrams"))
        dia_cts = _num(it.get("diamondCarats") or factory_data.get("diamondCarats") or specs.get("diamondCarats"))
        if gross_wt <= 0 and net_wt > 0:
            gross_wt = round(net_wt + dia_cts * 0.2, 3)

        gold_rate = _num(it.get("goldRatePerGram") or specs.get("goldRatePerGram"))
        if gold_rate <= 0:
            from core.metals import SILVER, metal_of_purity
            from inventory.services import resolve_purity_percentage
            std_pct = _num(resolve_purity_percentage(purity) or 0)
            base_fine = _num(rates.get("silver") if metal_of_purity(purity) == SILVER else rates.get("gold24k"))
            if ret_touch > 0 and base_fine > 0 and (std_pct <= 0 or abs(ret_touch - std_pct) > 0.05):
                gold_rate = round(base_fine * ret_touch / 100.0, 2)
            else:
                gold_rate = _purity_rate(purity, rates)
        gold_val = _num(it.get("goldValue")) or round(net_wt * gold_rate, 2)  # keep paise

        dia_items = factory_data.get("diamondItems") if idx == 0 else None
        cad_dia_items = ((workflow.get("cadData") or {}).get("diamondBreakdown") if isinstance(workflow.get("cadData"), dict) else None) if idx == 0 else None
        dia_breakdown = list(it.get("diamondBreakdown") or [])
        if not dia_breakdown and isinstance(dia_items, list) and dia_items:
            for d in dia_items:
                d_cts = _num(d.get("carats"))
                d_rate = _num(d.get("ratePerCarat") or pricing_defaults.get("invoiceMeleeDiamondPerCarat"))
                d_type = str(d.get("diamondType") or d.get("stoneType") or "").strip()
                dia_breakdown.append({
                    "shape": d.get("shape") or "Round",
                    "code": d.get("lotNumber") or d_type or "Round",
                    **({"diamondType": d_type} if d_type else {}),
                    "size": d.get("sieveSize") or "2.00MM",
                    "pieces": int(_num(d.get("pieces")) or (1 if d_cts > 0 else 0)),
                    "carats": d_cts,
                    "rate": d_rate,
                    # carats x rate to the paisa (older orders saved a rounded amount)
                    "amount": round(d_cts * d_rate, 2) if d_cts > 0 and d_rate > 0 else _num(d.get("amount")),
                })

        row_stone_types = [
            str(r.get("diamondType") or r.get("stoneType") or "").strip()
            for r in (dia_breakdown or dia_items or cad_dia_items or [])
            if isinstance(r, dict) and str(r.get("diamondType") or r.get("stoneType") or "").strip()
        ]
        raw_stone_type = (
            it.get("stoneType")
            or (row_stone_types[0] if row_stone_types else "")
            or specs.get("stonePreference")
            or ""
        )
        raw_stone_l = str(raw_stone_type or "").lower()
        if "mois" in raw_stone_l or "moz" in raw_stone_l:
            resolved_stone_type = "Moissanite"
        elif "natural" in raw_stone_l or "mined" in raw_stone_l:
            resolved_stone_type = "Natural Diamond"
        elif "lab" in raw_stone_l or "cvd" in raw_stone_l or "hpht" in raw_stone_l:
            resolved_stone_type = "Lab-Grown"
        else:
            resolved_stone_type = str(raw_stone_type).strip()

        dia_pcs = int(_num(it.get("diamondPieces") or factory_data.get("diamondPieces") or sum(_num(d.get("pieces")) for d in dia_breakdown)))
        if dia_pcs == 0 and dia_cts > 0:
            dia_pcs = 1
        dia_amt = _num(it.get("diamondValue")) or sum(_num(d.get("amount")) for d in dia_breakdown)
        dia_rate = _num(it.get("diamondRatePerCarat") or specs.get("diamondRatePerCarat")) or (round(dia_amt / dia_cts, 2) if dia_cts > 0 and dia_amt > 0 else _num(pricing_defaults.get("invoiceMeleeDiamondPerCarat")))
        if dia_amt <= 0 and dia_cts > 0 and dia_rate > 0:
            dia_amt = round(dia_cts * dia_rate, 2)
        elif dia_cts > 0 and dia_amt > 0:
            dia_rate = round(dia_amt / dia_cts, 2)

        making_amt = _num(it.get("makingCharges")) or (_num(factory_data.get("goldMakingCharges")) + _num(factory_data.get("diamondSettingCharges")))
        making_rate = _num(it.get("makingRatePerGram") or it.get("labourRatePerGram") or specs.get("labourRatePerGram")) or _num(pricing_defaults.get("invoiceMakingRatePerGram"))
        if making_amt <= 0 and net_wt > 0 and making_rate > 0:
            making_amt = round(net_wt * making_rate, 2)
        elif making_amt > 0 and net_wt > 0:
            making_rate = round(making_amt / net_wt, 2)

        computed_total = round(gold_val + dia_amt + making_amt, 2)
        item_total = _num(it.get("totalAmount")) or _num(it.get("amount")) or (round(taxable_total, 2) if idx == 0 and taxable_total > 0 else computed_total)

        # Keep component breakup mathematically consistent with the billed taxable line total.
        if len(raw_items) == 1 and item_total > 0 and abs(computed_total - item_total) >= 0.5 and computed_total > 0:
            scale = item_total / computed_total
            gold_val = round(gold_val * scale, 2)
            dia_amt = round(dia_amt * scale, 2)
            making_amt = round(max(0.0, item_total - gold_val - dia_amt), 2)
            if net_wt > 0:
                gold_rate = round(gold_val / net_wt, 2)
                making_rate = round(making_amt / net_wt, 2)
            if dia_cts > 0 and dia_amt > 0:
                dia_rate = round(dia_amt / dia_cts, 2)
            for d_row in dia_breakdown:
                d_row_cts = _num(d_row.get("carats"))
                d_row_amt = round(_num(d_row.get("amount")) * scale, 2)
                d_row["amount"] = d_row_amt
                if d_row_cts > 0:
                    d_row["rate"] = round(d_row_amt / d_row_cts, 2)
            if len(dia_breakdown) == 1 and dia_amt > 0:
                dia_breakdown[0]["amount"] = dia_amt
                if _num(dia_breakdown[0].get("carats")) > 0:
                    dia_breakdown[0]["rate"] = round(dia_amt / _num(dia_breakdown[0].get("carats")), 2)

        enriched.append({
            **it,
            "id": it.get("id") or f"item-{idx + 1}",
            "stockId": it.get("stockId") or stock_data.get("stockId") or "",
            "designNumber": it.get("designNumber") or instance.design_number or f"DES-{idx + 1:03d}",
            "sku": it.get("sku") or stock_data.get("sku") or instance.design_number or "",
            "tagNumber": it.get("tagNumber") or stock_data.get("tagNumber") or "",
            "description": it.get("description") or it.get("title") or instance.title or "Custom Fine Jewellery",
            "category": it.get("category") or specs.get("category") or meta.get("category") or "Rings",
            "metalColor": it.get("metalColor") or specs.get("color") or "Yellow Gold",
            "ringSize": it.get("ringSize") or specs.get("ringSize") or "Standard",
            "hsnCode": it.get("hsnCode") or hsn_default,
            "goldPurity": purity,
            **({"stoneType": resolved_stone_type} if resolved_stone_type else {}),
            **({"tunch": ret_touch} if ret_touch > 0 else {}),
            "grossWeightGrams": gross_wt,
            "netWeightGrams": net_wt,
            "goldRatePerGram": gold_rate,
            "goldValue": gold_val,
            "diamondCarats": dia_cts,
            "diamondPieces": dia_pcs,
            "diamondRatePerCarat": dia_rate,
            "diamondValue": dia_amt,
            **({"diamondBreakdown": dia_breakdown} if dia_breakdown else {}),
            "makingRatePerGram": making_rate,
            "makingCharges": making_amt,
            "totalAmount": item_total,
        })
    return enriched
