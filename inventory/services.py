from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.base import make_code, now_iso
from core.services.rates import get_rates_dict
from core.services.settings import get_settings_data
from inventory.models import BullionStock, DiamondLot, InventoryCountSession, JewelleryStock
from inventory.serializers import InventoryCountSessionSerializer

BAD_STATES = ["SOLD", "DELIVERED", "EXHAUSTED", "ON_APPROVAL", "AT_HALLMARKING"]

# Scrap / dust returned by karigars is kept as its own bullion batch until it
# has been refined, so it is never issued or counted as usable gold.
SCRAP_STATUS = "SCRAP_PENDING_REFINING"
REFINED_STATUS = "REFINED"
NOT_USABLE_BULLION = BAD_STATES + [SCRAP_STATUS, REFINED_STATUS]


def _available_jewellery():
    return JewelleryStock.objects.active().filter(pending_transfer_id="").exclude(status__in=BAD_STATES)


def _available_bullion():
    return BullionStock.objects.active().filter(pending_transfer_id="", weight_grams__gt=0.0001).exclude(status__in=NOT_USABLE_BULLION)


def _available_diamonds():
    return DiamondLot.objects.active().filter(pending_transfer_id="", available_carats__gt=0.0001).exclude(status__in=BAD_STATES)


def session_summary(session):
    seen = set((session.counted_items or []) if session else [])
    avail_j = list(_available_jewellery().values_list("id", flat=True))
    avail_b = list(_available_bullion().values_list("id", flat=True))
    avail_d = list(_available_diamonds().values_list("id", flat=True))
    counts = {
        "jewellery": {"expected": len(avail_j), "counted": sum(f"jewellery:{pk}" in seen for pk in avail_j)},
        "bullion": {"expected": len(avail_b), "counted": sum(f"bullion:{pk}" in seen for pk in avail_b)},
        "diamonds": {"expected": len(avail_d), "counted": sum(f"diamonds:{pk}" in seen for pk in avail_d)},
    }
    expected = sum(item["expected"] for item in counts.values())
    counted = sum(item["counted"] for item in counts.values())
    return {"expected": expected, "counted": counted, "remaining": max(0, expected - counted), "categories": counts}


def serialize_session(session):
    if not session:
        return None
    data = InventoryCountSessionSerializer(session).data
    data["summary"] = session_summary(session)
    return data


def active_session(session_code=None):
    qs = InventoryCountSession.objects.active().filter(status="active")
    if session_code:
        return qs.filter(session_code=session_code).first()
    return qs.first()


@transaction.atomic
def start_inventory_count():
    InventoryCountSession.objects.active().filter(status="active").update(status="paused")
    session = InventoryCountSession.objects.create(
        session_code=make_code("STK"),
        status="active",
        counted_items=[],
        scans=[],
    )
    return serialize_session(session)


@transaction.atomic
def scan_inventory_item(session_code, code):
    session = active_session(session_code)
    if not session:
        return None, "Start a new stocktake before scanning items."

    match = None
    j_q = Q(barcode__iexact=code) | Q(sku__iexact=code) | Q(tag_number__iexact=code)
    if code.isdigit():
        j_q |= Q(pk=int(code))
    item = JewelleryStock.objects.active().filter(j_q).first()
    if item:
        match = ("jewellery", item, item.title or item.sku)

    if not match:
        b_q = Q(barcode__iexact=code) | Q(batch_number__iexact=code)
        if code.isdigit():
            b_q |= Q(pk=int(code))
        item = BullionStock.objects.active().filter(b_q).first()
        if item:
            match = ("bullion", item, item.batch_number or item.metal_type)

    if not match:
        d_q = Q(barcode__iexact=code) | Q(lot_number__iexact=code)
        if code.isdigit():
            d_q |= Q(pk=int(code))
        item = DiamondLot.objects.active().filter(d_q).first()
        if item:
            match = ("diamonds", item, item.lot_number or item.classification)

    if not match:
        return None, f"No vault item matches {code}."

    category, obj, label = match
    if obj.pending_transfer_id or str(obj.status or "").upper() in BAD_STATES:
        return None, "Item is not physically available vault stock."

    item_key = f"{category}:{obj.pk}"
    counted = list(session.counted_items or [])
    scans = list(session.scans or [])
    duplicate = item_key in counted
    if not duplicate:
        counted.append(item_key)
        scans.insert(0, {
            "code": code,
            "category": category,
            "itemId": str(obj.pk),
            "label": label,
            "scannedAt": now_iso(),
        })
        session.counted_items = counted
        session.scans = scans
        session.save(update_fields=["counted_items", "scans", "updated_at"])

    return {**serialize_session(session), "duplicate": duplicate}, None


@transaction.atomic
def finish_inventory_count(session_code):
    session = active_session(session_code)
    if not session:
        return None
    session.status = "completed"
    session.finished_at = timezone.now()
    session.save(update_fields=["status", "finished_at", "updated_at"])
    return serialize_session(session)


@transaction.atomic
def clear_inventory():
    JewelleryStock.objects.active().update(is_active=False)
    BullionStock.objects.active().update(is_active=False)
    DiamondLot.objects.active().update(is_active=False)
    InventoryCountSession.objects.active().update(is_active=False)


def inventory_overview():
    rates = get_rates_dict()
    gold_24k = float(rates.get("gold24k") or 0)
    avail_j = _available_jewellery()
    avail_b = _available_bullion()
    avail_d = _available_diamonds()

    agg_j = avail_j.aggregate(
        gross=Sum("gross_weight_grams"),
        net=Sum("net_weight_grams"),
        carats=Sum("diamond_carats"),
        cost=Sum("cost_price"),
        tag=Sum("selling_price"),
    )
    gross = float(agg_j["gross"] or 0)
    net = float(agg_j["net"] or 0)
    j_carats = float(agg_j["carats"] or 0)
    cost = float(agg_j["cost"] or 0)
    tag_value = float(agg_j["tag"] or 0)

    # Gold bullion as before; silver bullion valued at the fine silver rate.
    silver_fine_rate = float(rates.get("silver") or 0)
    bullion_rows = list(avail_b.filter(metal="GOLD").values("weight_grams", "purity_percentage"))
    bullion_grams = sum(float(r["weight_grams"] or 0) for r in bullion_rows)
    bullion_value = sum(
        float(r["weight_grams"] or 0) * float(r["purity_percentage"] or 99.9) / 100 * gold_24k
        for r in bullion_rows
    )
    silver_rows = list(avail_b.filter(metal="SILVER").values("weight_grams", "purity_percentage"))
    silver_grams = sum(float(r["weight_grams"] or 0) for r in silver_rows)
    silver_value = sum(
        float(r["weight_grams"] or 0) * float(r["purity_percentage"] or 99.9) / 100 * silver_fine_rate
        for r in silver_rows
    )

    diamond_rows = list(avail_d.values("available_carats", "available_pieces", "rate_per_carat"))
    diamond_carats = sum(float(r["available_carats"] or 0) for r in diamond_rows)
    diamond_pieces = sum(int(r["available_pieces"] or 0) for r in diamond_rows)
    diamond_value = sum(round(float(r["available_carats"] or 0) * float(r["rate_per_carat"] or 0)) for r in diamond_rows)

    settings_cats = (get_settings_data().get("jewellery") or {}).get("categories", [])
    item_cats = list(avail_j.values_list("category", flat=True).distinct())
    categories = sorted({c for c in [*settings_cats, *item_cats] if c})
    breakdown = []
    for cat in categories:
        cat_qs = avail_j.filter(category=cat)
        count = cat_qs.count()
        if count:
            cat_agg = cat_qs.aggregate(gross=Sum("gross_weight_grams"), val=Sum("selling_price"))
            breakdown.append({
                "category": cat,
                "count": count,
                "grossWeight": float(cat_agg["gross"] or 0),
                "valuation": float(cat_agg["val"] or 0),
            })

    sold_count = JewelleryStock.objects.active().filter(status__in=["SOLD", "DELIVERED"]).count()
    return {
        "totalJewelleryCount": avail_j.count(),
        "soldJewelleryCount": sold_count,
        "totalJewelleryGrossWt": round(gross, 3),
        "totalJewelleryNetWt": round(net, 3),
        "totalJewelleryDiamondCts": round(j_carats, 3),
        "scrapGoldPendingRefiningGrams": round(float(
            BullionStock.objects.active().filter(status=SCRAP_STATUS).aggregate(t=Sum("weight_grams"))["t"] or 0), 3),
        "totalJewelleryCostValuation": round(cost, 2),
        "totalJewelleryTagValuation": round(tag_value, 2),
        "totalBullionGrams": round(bullion_grams, 3),
        "totalBullionValuation": round(bullion_value, 2),
        "totalSilverBullionGrams": round(silver_grams, 3),
        "totalSilverBullionValuation": round(silver_value, 2),
        "totalLooseDiamondCarats": round(diamond_carats, 3),
        "totalLooseDiamondPieces": diamond_pieces,
        "totalDiamondValuation": round(diamond_value, 2),
        "grandTotalVaultValuation": round(cost + bullion_value + silver_value + diamond_value, 2),
        "categoryBreakdown": breakdown,
    }


def available_resources():
    from karigar.models import PartyLedgerEntry
    bullion = BullionStock.objects.active().exclude(status__in=["EXHAUSTED", SCRAP_STATUS, REFINED_STATUS])
    diamonds = DiamondLot.objects.active().exclude(status="EXHAUSTED")
    gold = float(bullion.filter(metal="GOLD").aggregate(total=Sum("weight_grams"))["total"] or 0)
    silver = float(bullion.filter(metal="SILVER").aggregate(total=Sum("weight_grams"))["total"] or 0)
    scrap = float(BullionStock.objects.active().filter(status=SCRAP_STATUS, metal="GOLD")
                  .aggregate(total=Sum("weight_grams"))["total"] or 0)
    silver_scrap = float(BullionStock.objects.active().filter(status=SCRAP_STATUS, metal="SILVER")
                         .aggregate(total=Sum("weight_grams"))["total"] or 0)
    d_agg = diamonds.aggregate(cts=Sum("available_carats"), pcs=Sum("available_pieces"))
    carats = float(d_agg["cts"] or 0)
    pieces = int(d_agg["pcs"] or 0)

    cash_qs = PartyLedgerEntry.objects.active().filter(payment_mode__icontains="cash")
    credits = float(cash_qs.filter(transaction_type="CREDIT").aggregate(total=Sum("amount"))["total"] or 0)
    debits = float(cash_qs.filter(transaction_type="DEBIT").aggregate(total=Sum("amount"))["total"] or 0)
    bullion_batches = [
        {
            "id": str(b.pk),
            "batchNumber": b.batch_number,
            "metalType": b.metal_type,
            "metal": b.metal or "GOLD",
            "purityPercentage": float(b.purity_percentage or 0),
            "weightGrams": round(float(b.weight_grams or 0), 3),
            "fineWeightGrams": round(float(b.fine_weight_grams or 0), 3),
            "ratePerGram": float(b.rate_per_gram or 0),
            "supplierName": b.supplier_name or "",
            "location": b.location or "",
        }
        for b in bullion.filter(weight_grams__gt=0.0001).order_by("created_at", "pk")
    ]
    return {
        "goldGrams": round(gold, 3),
        "scrapGoldGrams": round(scrap, 3),
        "silverGrams": round(silver, 3),
        "scrapSilverGrams": round(silver_scrap, 3),
        "diamondCarats": round(carats, 3),
        "diamondPieces": pieces,
        "cashInDrawer": round(max(0.0, credits - debits), 2),
        "bullionBatchesCount": bullion.count(),
        "bullionBatches": bullion_batches,
        "diamondPacketsCount": diamonds.count(),
    }


@transaction.atomic
def bulk_scan_inventory_items(session_code, codes):
    results = {"matched": [], "duplicates": [], "missing": []}
    for raw in codes or []:
        code = str(raw or "").strip()
        if not code:
            continue
        data, err = scan_inventory_item(session_code, code)
        if err:
            results["missing"].append({"code": code, "reason": err})
        elif data.get("duplicate"):
            results["duplicates"].append(code)
        else:
            results["matched"].append(data.get("scanned"))
    session = active_session(session_code)
    return {"session": serialize_session(session), "results": results}


@transaction.atomic
def assort_diamond_packets(payload):
    from decimal import Decimal
    from core.base import make_code
    from inventory.models import StoneAssortmentLog, StockMovement
    from inventory.serializers import StoneAssortmentLogSerializer

    data = dict(payload or {})
    source_id = data.get("sourceLotId") or data.get("source_lot_id")
    source_lot = DiamondLot.objects.active().select_for_update().filter(pk=int(source_id)).first() if str(source_id).isdigit() else None
    if not source_lot:
        raise ValueError("Select a valid source diamond packet.")

    src_cts = Decimal(str(data.get("sourceCarats") or data.get("source_carats") or 0))
    src_pcs = int(data.get("sourcePieces") or data.get("source_pieces") or 0)
    out_cts = Decimal(str(data.get("outputCarats") or data.get("output_carats") or src_cts))
    out_pcs = int(data.get("outputPieces") or data.get("output_pieces") or src_pcs)
    if src_cts <= 0:
        raise ValueError("Source carats to assort must be greater than zero.")
    if source_lot.available_carats < src_cts:
        raise ValueError(f"Insufficient carats in lot {source_lot.lot_number} (available: {source_lot.available_carats}).")

    loss_cts = max(Decimal("0.000"), src_cts - out_cts)
    action_type = str(data.get("actionType") or "SPLIT_PARCEL").upper()

    target_id = data.get("targetLotId") or data.get("target_lot_id")
    target_lot = DiamondLot.objects.active().select_for_update().filter(pk=int(target_id)).first() if str(target_id).isdigit() else None
    if not target_lot and out_cts > 0:
        target_lot = DiamondLot.objects.create(
            lot_number=data.get("newLotNumber") or make_code("ASSORT"),
            barcode=make_code("DIA"),
            classification=data.get("classification") or source_lot.classification,
            shape=data.get("shape") or source_lot.shape,
            color=data.get("color") or source_lot.color,
            clarity=data.get("clarity") or source_lot.clarity,
            sieve_size=data.get("sieveSize") or source_lot.sieve_size,
            total_carats=out_cts,
            available_carats=out_cts,
            total_pieces=out_pcs,
            available_pieces=out_pcs,
            rate_per_carat=Decimal(str(data.get("ratePerCarat") or source_lot.rate_per_carat or 0)),
            location=data.get("location") or source_lot.location,
            status="IN_STOCK",
        )
    elif target_lot:
        target_lot.total_carats += out_cts
        target_lot.available_carats += out_cts
        target_lot.total_pieces += out_pcs
        target_lot.available_pieces += out_pcs
        target_lot.status = "IN_STOCK"
        target_lot.save(update_fields=["total_carats", "available_carats", "total_pieces", "available_pieces", "status", "updated_at"])

    source_lot.available_carats = max(Decimal("0.000"), source_lot.available_carats - src_cts)
    source_lot.available_pieces = max(0, source_lot.available_pieces - src_pcs)
    if source_lot.available_carats <= Decimal("0.0001"):
        source_lot.status = "EXHAUSTED"
    else:
        source_lot.status = "PARTIALLY_ISSUED"
    source_lot.save(update_fields=["available_carats", "available_pieces", "status", "updated_at"])

    assortment_no = make_code("ASRT")
    StockMovement.objects.create(
        category="diamonds",
        item_id=str(source_lot.pk),
        sku_or_lot=source_lot.lot_number,
        movement_type="ASSORT_OUT",
        carats_delta=-src_cts,
        reference_number=assortment_no,
        note=f"{action_type} into {target_lot.lot_number if target_lot else 'new'}",
    )
    if target_lot:
        StockMovement.objects.create(
            category="diamonds",
            item_id=str(target_lot.pk),
            sku_or_lot=target_lot.lot_number,
            movement_type="ASSORT_IN",
            carats_delta=out_cts,
            reference_number=assortment_no,
            note=f"From {source_lot.lot_number}",
        )

    log = StoneAssortmentLog.objects.create(
        assortment_number=assortment_no,
        assortment_date=data.get("assortmentDate") or now_iso()[:10],
        action_type=action_type,
        source_lot=source_lot,
        target_lot=target_lot,
        source_carats=src_cts,
        source_pieces=src_pcs,
        output_carats=out_cts,
        output_pieces=out_pcs,
        loss_carats=loss_cts,
        notes=data.get("notes") or "",
    )
    return StoneAssortmentLogSerializer(log).data


class InsufficientStock(ValueError):
    pass


class StockRuleError(ValueError):
    """A stock request that breaks a rule; the message is shown to staff."""


def issue_bullion(grams, reference_number="", note="", movement_type="FACTORY_ISSUE", batch_id=None, metal="GOLD"):
    """Deduct `grams` of bullion (from a chosen batch or FIFO oldest first) and log movements.

    metal: GOLD or SILVER - only bars of that metal are used, so a silver
    order never takes gold from the vault (or the other way round).

    Must run inside a transaction. Fine weight is reduced in proportion to
    each lot's purity rather than gram-for-gram, so 22K bullion keeps a
    correct fine balance. Raises InsufficientStock (nothing is deducted) if
    the chosen batch or total vault holds less than requested.
    """
    from decimal import Decimal

    from inventory.models import BullionStock, StockMovement

    grams = Decimal(str(grams))
    if grams <= 0:
        return []
    if batch_id not in (None, ""):
        batch_ref = str(batch_id).strip()
        q = Q(batch_number=batch_ref)
        if batch_ref.isdigit():
            q |= Q(pk=int(batch_ref))
        lot = BullionStock.objects.active().select_for_update().filter(q).first()
        if lot is None:
            raise StockRuleError("Selected gold bullion batch was not found in the vault.")
        if (lot.metal or "GOLD") != metal:
            raise StockRuleError(f"Batch {lot.batch_number} is {(lot.metal or 'GOLD').lower()}, "
                                 f"but this work needs {metal.lower()}.")
        if lot.status in NOT_USABLE_BULLION:
            raise StockRuleError(f"Batch {lot.batch_number} ({lot.status}) is not usable vault stock.")
        if grams > lot.weight_grams:
            raise InsufficientStock(
                f"Batch {lot.batch_number} has {lot.weight_grams:.3f} g available; {grams:.3f} g requested."
            )
        lots = [lot]
    else:
        lots = list(
            BullionStock.objects.active().select_for_update()
            .exclude(status__in=["EXHAUSTED", "SOLD", SCRAP_STATUS, REFINED_STATUS]).filter(weight_grams__gt=0, metal=metal)
            .order_by("created_at", "pk")
        )
        available = sum((lot.weight_grams for lot in lots), Decimal("0"))
        if grams > available:
            raise InsufficientStock(f"Insufficient {metal.lower()} bullion stock: {grams:.3f} g requested, "
                                    f"{available:.3f} g available.")

    remaining = grams
    movements = []
    for lot in lots:
        if remaining <= 0:
            break
        take = min(lot.weight_grams, remaining)
        if lot.weight_grams > 0 and lot.fine_weight_grams:
            fine_take = (lot.fine_weight_grams * take / lot.weight_grams).quantize(Decimal("0.001"))
        else:
            fine_take = Decimal("0")
        lot.weight_grams -= take
        lot.fine_weight_grams = max(Decimal("0"), lot.fine_weight_grams - fine_take)
        if lot.weight_grams <= 0:
            lot.weight_grams = Decimal("0")
            lot.fine_weight_grams = Decimal("0")
            lot.status = "EXHAUSTED"
        lot.save(update_fields=["weight_grams", "fine_weight_grams", "status", "updated_at"])
        movements.append(StockMovement.objects.create(
            category="bullion", item_id=str(lot.pk), sku_or_lot=lot.batch_number,
            movement_type=movement_type, weight_delta=-take,
            reference_number=reference_number, note=note,
        ))
        remaining -= take
    return movements


# ---------------------------------------------------------------------------
# Material returns, diamonds by lot, scrap refining and traceability.
#
# Every movement is written to StockMovement with the order number (factory
# work) or job card number (karigar work) as its reference, so the gold
# batches and diamond lots that went into a piece can be traced afterwards.
# All of these must run inside a transaction.
# ---------------------------------------------------------------------------
from decimal import Decimal as _D  # noqa: E402

GRAM = _D("0.001")
GOLD_IN_TYPES = ("KARIGAR_RETURN", "SCRAP_RETURN")


def _dec(value):
    try:
        number = _D(str(value if value not in (None, "") else 0))
    except Exception:
        return _D("0")
    return number if number.is_finite() else _D("0")


def _issued_bullion(reference_number):
    """[(lot, grams)] issued under a reference, from the movement log."""
    from inventory.models import StockMovement

    if not reference_number:
        return []
    rows = StockMovement.objects.filter(category="bullion", reference_number=reference_number, weight_delta__lt=0)
    lots = {str(l.pk): l for l in BullionStock.objects.filter(pk__in=[r.item_id for r in rows if r.item_id.isdigit()])}
    return [(lots[r.item_id], -r.weight_delta) for r in rows if r.item_id in lots]


def issued_gold_profile(reference_number):
    """Weighted purity (%) and cost per gram of the gold issued under a reference."""
    issued = _issued_bullion(reference_number)
    grams = sum((g for _, g in issued), _D("0"))
    if grams <= 0:
        return None, _D("0")
    purity = sum((lot.purity_percentage * g for lot, g in issued), _D("0")) / grams
    cost = sum((_dec(lot.rate_per_gram) * g for lot, g in issued), _D("0")) / grams
    return purity.quantize(_D("0.01")), cost.quantize(_D("0.01"))


def receive_bullion(grams, *, scrap, source, reference_number="", note="", purity_percentage=None, rate_per_gram=None,
                    fallback_purity=None, metal=None):
    """Put gold handed back by a karigar into the vault as a new batch.

    Unused gold becomes a usable batch at the purity it was issued at. Scrap
    becomes a SCRAP_PENDING_REFINING batch that issuing skips until it is
    refined (see refine_scrap). Purity and cost default to those of the gold
    issued under the same reference.
    """
    from core.base import make_code
    from inventory.models import StockMovement

    grams = _dec(grams).quantize(GRAM)
    if grams <= 0:
        return None
    issued_purity, issued_cost = issued_gold_profile(reference_number)
    if purity_percentage not in (None, ""):
        purity = _dec(purity_percentage).quantize(_D("0.01"))
    else:
        purity = issued_purity or (_dec(fallback_purity).quantize(_D("0.01")) if fallback_purity else None) or _D("99.90")
    if rate_per_gram not in (None, ""):
        rate = _dec(rate_per_gram)
    elif issued_purity and issued_purity > 0 and issued_cost > 0 and purity != issued_purity:
        rate = (issued_cost * purity / issued_purity).quantize(_D("0.01"))
    else:
        rate = issued_cost
    movement_type = "SCRAP_RETURN" if scrap else "KARIGAR_RETURN"
    # Same metal as what was issued under this reference (silver comes back as silver).
    if metal is None:
        issued = _issued_bullion(reference_number)
        metal = (issued[0][0].metal or "GOLD") if issued else "GOLD"
    word = "silver" if metal == "SILVER" else "gold"
    batch = BullionStock.objects.create(
        batch_number=make_code("SCRAP" if scrap else "RET"),
        metal=metal,
        metal_type=f"Scrap {word} ({purity}%) - pending refining" if scrap else f"Returned {word} ({purity}%)",
        purity_percentage=purity,
        weight_grams=grams,
        fine_weight_grams=(grams * purity / 100).quantize(GRAM),
        rate_per_gram=rate,
        total_purchase_cost=(rate * grams).quantize(_D("0.01")),
        entry_type=movement_type,
        supplier_name=source or "",
        voucher_number=reference_number or "",
        location="Scrap Box" if scrap else "Main Safe Vault",
        status=SCRAP_STATUS if scrap else "IN_STOCK",
        extra={"returnedFrom": source or "", "reference": reference_number or ""},
    )
    StockMovement.objects.create(
        category="bullion", item_id=str(batch.pk), sku_or_lot=batch.batch_number,
        movement_type=movement_type, weight_delta=grams,
        reference_number=reference_number or "", note=note or f"Returned by {source}",
    )
    return batch


def refine_scrap(batch_id, refined_grams, refined_purity, note=""):
    """Close a scrap batch and add the refined gold as a usable batch.

    The difference in fine gold is the refining loss, recorded on both.
    """
    from core.base import make_code
    from inventory.models import StockMovement

    scrap = (BullionStock.objects.active().select_for_update()
             .filter(pk=int(batch_id) if str(batch_id).isdigit() else -1, status=SCRAP_STATUS).first())
    if scrap is None:
        raise StockRuleError("Scrap batch not found or already refined.")
    refined_grams = _dec(refined_grams).quantize(GRAM)
    refined_purity = _dec(refined_purity)
    if refined_grams <= 0 or not (0 < refined_purity <= 100):
        raise StockRuleError("Enter the refined weight and a purity between 0 and 100%.")
    refined_fine = (refined_grams * refined_purity / 100).quantize(GRAM)
    if refined_fine > scrap.fine_weight_grams + GRAM:
        raise StockRuleError("Refined fine gold can't exceed the fine gold in the scrap.")
    loss = (scrap.fine_weight_grams - refined_fine).quantize(GRAM)
    rate = (_dec(scrap.total_purchase_cost) / refined_grams).quantize(_D("0.01")) if refined_grams else _D("0")
    refined = BullionStock.objects.create(
        batch_number=make_code("REF"),
        metal=scrap.metal or "GOLD",
        metal_type=f"Refined {'silver' if scrap.metal == 'SILVER' else 'gold'} ({refined_purity}%)",
        purity_percentage=refined_purity,
        weight_grams=refined_grams,
        fine_weight_grams=refined_fine,
        rate_per_gram=rate,
        total_purchase_cost=_dec(scrap.total_purchase_cost),
        entry_type="REFINED_SCRAP",
        supplier_name=scrap.supplier_name,
        voucher_number=scrap.batch_number,
        status="IN_STOCK",
        extra={"refinedFrom": scrap.batch_number, "refiningLossFineGrams": float(loss)},
    )
    scraped_weight = scrap.weight_grams
    scrap.status = REFINED_STATUS
    scrap.weight_grams = _D("0")
    scrap.fine_weight_grams = _D("0")
    scrap.extra = {**(scrap.extra or {}), "refinedInto": refined.batch_number, "refiningLossFineGrams": float(loss)}
    scrap.save(update_fields=["status", "weight_grams", "fine_weight_grams", "extra", "updated_at"])
    StockMovement.objects.create(category="bullion", item_id=str(scrap.pk), sku_or_lot=scrap.batch_number,
                                 movement_type="SCRAP_TO_REFINER", weight_delta=-scraped_weight,
                                 reference_number=refined.batch_number, note=note or "Sent for refining")
    StockMovement.objects.create(category="bullion", item_id=str(refined.pk), sku_or_lot=refined.batch_number,
                                 movement_type="REFINED_INWARD", weight_delta=refined_grams,
                                 reference_number=scrap.batch_number,
                                 note=f"Refined from {scrap.batch_number}; refining loss {loss} g fine")
    return refined, loss


KARAT_PURITY = {"24K": "99.90", "22K": "91.60", "18K": "75.00", "14K": "58.50", "10K": "41.70", "9K": "37.50"}


def purity_for_karat(label):
    return KARAT_PURITY.get(str(label or "").upper().replace(" ", ""))


def resolve_purity_percentage(label, default=None):
    """Resolve a karat label ('18K', '18 Karat Gold') or percentage ('75%') to a Decimal."""
    import re
    from decimal import Decimal

    raw = str(label or "").strip()
    if not raw:
        return Decimal(str(default)).quantize(_D("0.01")) if default is not None else None
    exact = purity_for_karat(raw)
    if exact:
        return Decimal(exact)
    # A silver purity from the masters ('925' = 92.5%)
    from core.metals import SILVER, metal_of_purity, purity_factor

    if metal_of_purity(raw) == SILVER:
        factor = purity_factor(raw)
        if factor > 0:
            return (Decimal(str(factor)) * 100).quantize(_D("0.01"))
    upper = raw.upper().replace(" ", "")
    m_karat = re.search(r"(\d+(?:\.\d+)?)\s*(?:K|KT|KARAT)", upper)
    if m_karat:
        num = m_karat.group(1)
        if "." in num:
            num = num.rstrip("0").rstrip(".")
        mapped = KARAT_PURITY.get(f"{num}K")
        if mapped:
            return Decimal(mapped)
    m_num = re.search(r"(\d+(?:\.\d+)?)", raw)
    if m_num:
        val = Decimal(m_num.group(1))
        if Decimal("0") < val <= Decimal("100"):
            return val.quantize(_D("0.01"))
    return Decimal(str(default)).quantize(_D("0.01")) if default is not None else None


def _locked_lot(lot_ref):
    lot_ref = str(lot_ref or "").strip()
    if not lot_ref:
        return None
    q = Q(lot_number=lot_ref)
    if lot_ref.isdigit():
        q |= Q(pk=int(lot_ref))
    return DiamondLot.objects.active().select_for_update().filter(q).first()


def issue_diamonds(lot_ref, carats, pieces=0, *, reference_number="", note="", movement_type="FACTORY_ISSUE"):
    """Take diamonds out of one lot. The lot must be named; refuses a shortage."""
    from inventory.models import StockMovement

    carats = _dec(carats).quantize(GRAM)
    pieces = max(0, int(pieces or 0))
    if carats <= 0 and pieces <= 0:
        return None
    lot = _locked_lot(lot_ref)
    if lot is None:
        raise StockRuleError("Choose the diamond lot the stones are taken from.")
    if lot.status in ("EXHAUSTED", "SOLD") and carats > 0:
        raise InsufficientStock(f"Diamond lot {lot.lot_number} is exhausted.")
    if carats > lot.available_carats:
        raise InsufficientStock(
            f"Lot {lot.lot_number} has {lot.available_carats:.3f} ct available; {carats:.3f} ct requested.")
    if lot.total_pieces and pieces > lot.available_pieces:
        raise InsufficientStock(
            f"Lot {lot.lot_number} has {lot.available_pieces} pieces available; {pieces} requested.")
    lot.available_carats -= carats
    if lot.total_pieces:
        lot.available_pieces -= pieces
    if lot.available_carats <= 0:
        lot.available_carats = _D("0")
        lot.available_pieces = 0
        lot.status = "EXHAUSTED"
    lot.save(update_fields=["available_carats", "available_pieces", "status", "updated_at"])
    StockMovement.objects.create(category="diamonds", item_id=str(lot.pk), sku_or_lot=lot.lot_number,
                                 movement_type=movement_type, carats_delta=-carats,
                                 reference_number=reference_number or "", note=note)
    return lot


def return_diamonds(lot_ref, carats, pieces=0, *, reference_number="", note=""):
    """Put unused diamonds back into the lot they were issued from."""
    from inventory.models import StockMovement

    carats = _dec(carats).quantize(GRAM)
    pieces = max(0, int(pieces or 0))
    if carats <= 0 and pieces <= 0:
        return None
    lot = _locked_lot(lot_ref)
    if lot is None:
        raise StockRuleError("Choose the diamond lot the stones are returned to.")
    if lot.available_carats + carats > lot.total_carats + GRAM:
        raise StockRuleError(f"Returning {carats:.3f} ct would put lot {lot.lot_number} above its original "
                         f"{lot.total_carats:.3f} ct.")
    lot.available_carats += carats
    if lot.total_pieces:
        lot.available_pieces = min(lot.total_pieces, lot.available_pieces + pieces)
    if lot.status == "EXHAUSTED" and lot.available_carats > 0:
        lot.status = "IN_STOCK"
    lot.save(update_fields=["available_carats", "available_pieces", "status", "updated_at"])
    StockMovement.objects.create(category="diamonds", item_id=str(lot.pk), sku_or_lot=lot.lot_number,
                                 movement_type="KARIGAR_RETURN", carats_delta=carats,
                                 reference_number=reference_number or "", note=note)
    return lot


def returned_diamond_lot(carats, pieces=0, *, source, reference_number="", classification="", shape="", sieve_size=""):
    """Stones handed back whose lot isn't known become a lot of their own."""
    from core.base import make_code
    from inventory.models import StockMovement

    carats = _dec(carats).quantize(GRAM)
    if carats <= 0:
        raise StockRuleError("Enter the carats returned.")
    pieces = max(0, int(pieces or 0))
    lot = DiamondLot.objects.create(
        lot_number=make_code("RET-DIA"), classification=classification or "Returned diamonds",
        shape=shape or "Round", sieve_size=sieve_size, total_carats=carats, available_carats=carats,
        total_pieces=pieces, available_pieces=pieces, supplier_name=f"Returned by {source}",
        voucher_number=reference_number or "", status="IN_STOCK",
        extra={"returnedFrom": source, "reference": reference_number or ""},
    )
    StockMovement.objects.create(category="diamonds", item_id=str(lot.pk), sku_or_lot=lot.lot_number,
                                 movement_type="KARIGAR_RETURN", carats_delta=carats,
                                 reference_number=reference_number or "", note=f"Returned by {source} (lot not given)")
    return lot


def material_sources(reference_number, diamonds_set_carats=None):
    """Which gold batches and diamond lots went into work under a reference,
    net of anything handed back, with the material cost.

    `diamonds_set_carats` (the carats actually set in the piece) caps the
    diamond cost when fewer stones were set than issued and not returned.
    """
    from inventory.models import StockMovement

    if not reference_number:
        return {"gold": [], "diamonds": [], "goldCost": 0.0, "diamondCost": 0.0, "materialCost": 0.0}
    issued_lots = _issued_bullion(reference_number)
    gold = [{
        "batchId": str(lot.pk), "batchNumber": lot.batch_number, "grams": float(grams),
        "purityPercentage": float(lot.purity_percentage), "ratePerGram": float(lot.rate_per_gram or 0),
        "supplier": lot.supplier_name,
    } for lot, grams in issued_lots]
    ret_movements = list(StockMovement.objects.filter(
        category="bullion", reference_number=reference_number, movement_type__in=GOLD_IN_TYPES
    ))
    gold_returned = sum((m.weight_delta for m in ret_movements), _D("0"))
    gold_cost = sum(_D(str(g["grams"])) * _D(str(g["ratePerGram"])) for g in gold)
    issued_grams = sum(_D(str(g["grams"])) for g in gold)
    issued_fine = sum((lot.purity_percentage * g / _D("100") for lot, g in issued_lots), _D("0"))
    if issued_fine > 0 and ret_movements:
        ret_batches = {
            str(b.pk): b
            for b in BullionStock.objects.filter(
                pk__in=[int(m.item_id) for m in ret_movements if str(m.item_id).isdigit()]
            )
        }
        default_pct = (issued_fine * _D("100") / issued_grams) if issued_grams > 0 else _D("99.90")
        returned_fine = sum(
            ((ret_batches[m.item_id].purity_percentage if m.item_id in ret_batches else default_pct)
             * m.weight_delta / _D("100"))
            for m in ret_movements
        )
        gold_cost = gold_cost * max(_D("0"), issued_fine - returned_fine) / issued_fine
    elif issued_grams > 0 and gold_returned > 0:
        gold_cost = gold_cost * max(_D("0"), issued_grams - gold_returned) / issued_grams

    per_lot = {}
    for m in StockMovement.objects.filter(category="diamonds", reference_number=reference_number):
        per_lot[m.item_id] = per_lot.get(m.item_id, _D("0")) - m.carats_delta  # issued positive, returns negative
    lots = {str(l.pk): l for l in DiamondLot.objects.filter(pk__in=[k for k in per_lot if k.isdigit()])}
    diamonds = []
    for lot_id, net in per_lot.items():
        lot = lots.get(lot_id)
        if lot is None or net <= 0:
            continue
        diamonds.append({
            "lotId": lot_id, "lotNumber": lot.lot_number, "carats": float(net),
            "classification": lot.classification, "shape": lot.shape,
            "ratePerCarat": float(lot.rate_per_carat or 0), "supplier": getattr(lot, "supplier_name", ""),
        })
    net_carats = sum(_D(str(d["carats"])) for d in diamonds)
    diamond_cost = sum(_D(str(d["carats"])) * _D(str(d["ratePerCarat"])) for d in diamonds)
    if diamonds_set_carats is not None and net_carats > 0 and _dec(diamonds_set_carats) < net_carats:
        diamond_cost = diamond_cost * _dec(diamonds_set_carats) / net_carats
    return {
        "gold": gold,
        "goldReturnedGrams": float(gold_returned),
        "diamonds": diamonds,
        "goldCost": float(round(gold_cost, 2)),
        "diamondCost": float(round(diamond_cost, 2)),
        "materialCost": float(round(gold_cost + diamond_cost, 2)),
    }
