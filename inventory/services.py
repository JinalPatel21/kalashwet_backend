from time import time
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.base import now_iso
from core.services.rates import get_rates_dict
from core.services.settings import get_settings_data
from inventory.models import BullionStock, DiamondLot, InventoryCountSession, JewelleryStock
from inventory.serializers import InventoryCountSessionSerializer

BAD_STATES = ["SOLD", "DELIVERED", "EXHAUSTED", "ON_APPROVAL", "AT_HALLMARKING"]


def _available_jewellery():
    return JewelleryStock.objects.active().filter(pending_transfer_id="").exclude(status__in=BAD_STATES)


def _available_bullion():
    return BullionStock.objects.active().filter(pending_transfer_id="", weight_grams__gt=0.0001).exclude(status__in=BAD_STATES)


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
        session_code=f"STOCKTAKE-{int(time() * 1000)}",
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

    bullion_rows = list(avail_b.values("weight_grams", "purity_percentage"))
    bullion_grams = sum(float(r["weight_grams"] or 0) for r in bullion_rows)
    bullion_value = sum(
        float(r["weight_grams"] or 0) * float(r["purity_percentage"] or 99.9) / 100 * gold_24k
        for r in bullion_rows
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
        "totalJewelleryCostValuation": round(cost),
        "totalJewelleryTagValuation": round(tag_value),
        "totalBullionGrams": round(bullion_grams, 3),
        "totalBullionValuation": round(bullion_value),
        "totalLooseDiamondCarats": round(diamond_carats, 3),
        "totalLooseDiamondPieces": diamond_pieces,
        "totalDiamondValuation": round(diamond_value),
        "grandTotalVaultValuation": round(cost + bullion_value + diamond_value),
        "categoryBreakdown": breakdown,
    }


def available_resources():
    from karigar.models import PartyLedgerEntry
    bullion = BullionStock.objects.active().exclude(status="EXHAUSTED")
    diamonds = DiamondLot.objects.active().exclude(status="EXHAUSTED")
    gold = float(bullion.aggregate(total=Sum("weight_grams"))["total"] or 0)
    d_agg = diamonds.aggregate(cts=Sum("available_carats"), pcs=Sum("available_pieces"))
    carats = float(d_agg["cts"] or 0)
    pieces = int(d_agg["pcs"] or 0)

    cash_qs = PartyLedgerEntry.objects.active().filter(payment_mode__icontains="cash")
    credits = float(cash_qs.filter(transaction_type="CREDIT").aggregate(total=Sum("amount"))["total"] or 0)
    debits = float(cash_qs.filter(transaction_type="DEBIT").aggregate(total=Sum("amount"))["total"] or 0)
    return {
        "goldGrams": round(gold, 3),
        "diamondCarats": round(carats, 3),
        "diamondPieces": pieces,
        "cashInDrawer": round(max(0.0, credits - debits), 2),
        "bullionBatchesCount": bullion.count(),
        "diamondPacketsCount": diamonds.count(),
    }
