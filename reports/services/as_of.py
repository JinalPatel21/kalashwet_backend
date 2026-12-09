"""Figures "as at the end of a chosen day", for the date picker in the top bar.

Live tables only hold today's state, so past figures are rebuilt from history:

* Stock: pieces / bars / lots added after the day are left out. A piece sold
  after the day counts as still in stock. Grams and carats are today's figure
  with every stock movement made after the day undone.
* Receivables: bills dated up to the day, less receipts, refunds and credit
  notes dated up to the day (cancelled-later bills still count).
* Karigar gold: their ledger entries up to the day.

Items deleted from the system are left out (their history is gone).
"""
from datetime import date
from decimal import Decimal

IN_STOCK_JEWELLERY = {"IN_STOCK", "ON_DISPLAY", "IN_VAULT", "AVAILABLE", "QC_HOLD"}
SOLD_STATES = {"SOLD", "DELIVERED", "INVOICED"}


def parse_day(value):
    """A past day as a date, or None for today / bad input (then live figures are used)."""
    try:
        day = date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None
    return day if day < date.today() else None


def _dec(value):
    try:
        return Decimal(str(value if value not in (None, "") else 0))
    except Exception:  # noqa: BLE001
        return Decimal("0")


def _day_of(value):
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _local_day(dt):
    from django.utils import timezone

    if dt is None:
        return None
    return timezone.localtime(dt).date() if timezone.is_aware(dt) else dt.date()


# ----------------------------------------------------------------- stock ----

def _sold_dates():
    """piece id -> day it was billed, from the bills themselves."""
    from billing.models import TaxInvoice

    by_id, by_tag, by_number = {}, {}, {}
    for inv in TaxInvoice.objects.all().only("invoice_number", "invoice_date", "items", "status", "metadata"):
        day = _day_of(inv.invoice_date)
        if day is None:
            continue
        by_number[inv.invoice_number] = day
        for line in inv.items or []:
            if not isinstance(line, dict):
                continue
            sid = str(line.get("stockId") or "").strip()
            tag = str(line.get("tagNumber") or "").strip().upper()
            if sid.isdigit():
                by_id.setdefault(int(sid), day)
            elif tag:
                by_tag.setdefault(tag, day)
    return by_id, by_tag, by_number


def jewellery_as_of(day):
    from inventory.models import JewelleryStock

    by_id, by_tag, by_number = _sold_dates()
    pieces = []
    for piece in JewelleryStock.objects.active():
        if _local_day(piece.created_at) and _local_day(piece.created_at) > day:
            continue  # came in after the day
        if piece.status in IN_STOCK_JEWELLERY:
            pieces.append(piece)
            continue
        if piece.status in SOLD_STATES:
            extra = piece.extra or {}
            sold = (by_number.get(str(extra.get("invoiceNumber") or "")) or _day_of(extra.get("soldAt"))
                    or by_id.get(piece.pk) or by_tag.get(str(piece.tag_number or "").upper())
                    or _local_day(piece.updated_at))
            if sold and sold > day:
                pieces.append(piece)  # still on the counter that day
        elif piece.status == "RETURNED_TO_SUPPLIER" and _local_day(piece.updated_at) > day:
            pieces.append(piece)
    return pieces


def _movements_after(category, day):
    """item id -> (weight delta, carats delta) of all movements after the day."""
    from django.db.models import Sum

    from inventory.models import StockMovement

    rows = (StockMovement.objects.filter(category=category, created_at__date__gt=day)
            .values("item_id").annotate(w=Sum("weight_delta"), c=Sum("carats_delta")))
    return {str(r["item_id"]): (_dec(r["w"]), _dec(r["c"])) for r in rows}


def bullion_as_of(day):
    """[(bar, grams that day)] for bars that had gold that day."""
    from inventory.models import BullionStock

    later = _movements_after("bullion", day)
    result = []
    for bar in BullionStock.objects.active():
        if _local_day(bar.created_at) and _local_day(bar.created_at) > day:
            continue
        grams = _dec(bar.weight_grams) - later.get(str(bar.pk), (Decimal("0"), Decimal("0")))[0]
        if grams > 0:
            result.append((bar, grams.quantize(Decimal("0.001"))))
    return result


def diamonds_as_of(day):
    """[(lot, carats that day)] for lots that had stones that day."""
    from inventory.models import DiamondLot

    later = _movements_after("diamonds", day)
    result = []
    for lot in DiamondLot.objects.active():
        if _local_day(lot.created_at) and _local_day(lot.created_at) > day:
            continue
        carats = _dec(lot.available_carats) - later.get(str(lot.pk), (Decimal("0"), Decimal("0")))[1]
        if carats > 0:
            result.append((lot, min(carats, _dec(lot.total_carats) or carats).quantize(Decimal("0.001"))))
    return result


# ----------------------------------------------------------- receivables ----

RECEIPT = {"INVOICE_PAYMENT": 1, "INVOICE_PAYMENT_REVERSAL": -1}
MONEY_BACK = {"INVOICE_REFUND", "SALES_RETURN_REFUND", "BILL_CANCEL_REFUND"}


def _bill_money_history():
    """invoice id -> list of (day, received +/-) from the ledger."""
    from karigar.models import PartyLedgerEntry

    history = {}
    for row in PartyLedgerEntry.objects.active().filter(extra__has_key="invoiceId").only(
            "entry_date", "category", "amount", "transaction_type", "extra"):
        inv_id = str((row.extra or {}).get("invoiceId") or "")
        day = _day_of(row.entry_date)
        if not inv_id or day is None:
            continue
        if row.category in RECEIPT:
            history.setdefault(inv_id, []).append((day, "paid", _dec(row.amount) * RECEIPT[row.category]))
        elif row.category in MONEY_BACK:
            history.setdefault(inv_id, []).append((day, "back", _dec(row.amount)))
    return history


def invoice_due_as_of(inv, day, history):
    """What the customer owed on this bill at the end of the day (None if the bill didn't exist yet)."""
    from billing.lifecycle import is_cancelled

    bill_day = _day_of(inv.invoice_date)
    if bill_day is None or bill_day > day:
        return None
    if is_cancelled(inv) or not inv.is_active:
        cancelled = _day_of((inv.metadata or {}).get("cancelledOn"))
        if cancelled is None or cancelled <= day:
            return None
    rows = history.get(str(inv.pk), [])
    paid_logged = sum((amt for _, kind, amt in rows if kind == "paid"), Decimal("0"))
    back_logged = sum((amt for _, kind, amt in rows if kind == "back"), Decimal("0"))
    # Money on the bill that has no dated receipt (e.g. an order advance) counts from the bill date.
    undated_paid = max(Decimal("0"), _dec(inv.paid_amount) - paid_logged)
    paid = undated_paid + sum((amt for d, kind, amt in rows if kind == "paid" and d <= day), Decimal("0"))
    wallet_back = sum((_dec(r.get("amount")) for r in inv.refunds or []
                       if isinstance(r, dict) and (_day_of(r.get("date")) or bill_day) <= day
                       and r.get("mode") == "Customer Wallet"), Decimal("0"))
    undated_back = max(Decimal("0"), _dec(inv.refunded_amount) - back_logged
                       - sum((_dec(r.get("amount")) for r in inv.refunds or []
                              if isinstance(r, dict) and r.get("mode") == "Customer Wallet"), Decimal("0")))
    back = undated_back + wallet_back + sum((amt for d, kind, amt in rows if kind == "back" and d <= day), Decimal("0"))
    credit_notes = sum((_dec(r.get("creditAmount")) for r in inv.returns or []
                        if isinstance(r, dict) and (_day_of(r.get("date")) or bill_day) <= day), Decimal("0"))
    return max(Decimal("0"), _dec(inv.total_amount) - credit_notes - (paid - back))


def receivables_as_of(day):
    """Customer money due at the end of the day: bills, plus orders not yet billed then."""
    from billing.models import TaxInvoice
    from orders.models import ManufacturingOrder

    history = _bill_money_history()
    invoices = list(TaxInvoice.objects.all())
    bills_total = Decimal("0")
    billed_orders = set()
    rows = []
    for inv in invoices:
        due = invoice_due_as_of(inv, day, history)
        if due is None:
            continue
        if inv.order_id:
            billed_orders.add(inv.order_id)
        bills_total += due
        if due > Decimal("0.5"):
            rows.append((inv, due))
    orders_total = Decimal("0")
    for order in ManufacturingOrder.objects.active():
        booked = _day_of(order.order_date) or _local_day(order.created_at)
        if order.status == "CANCELLED" or (booked and booked > day) or order.pk in billed_orders:
            continue
        # Order advances have no dated history: today's paid figure is used.
        orders_total += max(Decimal("0"), _dec(order.balance_due))
    return {"total": bills_total + orders_total, "bills": rows, "orders": orders_total}


# ---------------------------------------------------------- karigar gold ----

def karigar_gold_as_of(day):
    from karigar.models import PartyAccount
    from karigar.services.parties import balance_for_party

    total = 0.0
    parties = [p for p in PartyAccount.objects.active() if "KARIGAR" in (p.party_type or "").upper()]
    for party in parties:
        gold = balance_for_party(party, up_to=day.isoformat())["gold"]
        total += abs(gold)
    return round(total, 3), len(parties)


# ----------------------------------------------------- stock screen (as of) ----

def inventory_as_of(day):
    """The Stock & Vault screen as it stood at the end of the day: same row shapes
    as the normal lists, with that day's status / grams / carats."""
    from inventory.models import BullionStock, DiamondLot, JewelleryStock
    from inventory.serializers import BullionStockSerializer, DiamondLotSerializer, JewelleryStockSerializer

    in_stock = {p.pk for p in jewellery_as_of(day)}
    pieces = [p for p in JewelleryStock.objects.active()
              if not (_local_day(p.created_at) and _local_day(p.created_at) > day)]
    jewellery_rows = []
    for row, piece in zip(JewelleryStockSerializer(pieces, many=True).data, pieces):
        if piece.pk in in_stock and piece.status not in IN_STOCK_JEWELLERY:
            row = {**row, "status": (piece.extra or {}).get("statusBeforeSale") or "IN_STOCK"}
        jewellery_rows.append(row)

    grams = {bar.pk: g for bar, g in bullion_as_of(day)}
    bars = [b for b in BullionStock.objects.active() if not (_local_day(b.created_at) and _local_day(b.created_at) > day)]
    bullion_rows = []
    for row, bar in zip(BullionStockSerializer(bars, many=True).data, bars):
        g = float(grams.get(bar.pk, 0))
        row = {**row, "weightGrams": g}
        if g > 0 and row.get("status") in ("EXHAUSTED", "RETURNED_TO_SUPPLIER"):
            row["status"] = "IN_STOCK"
        bullion_rows.append(row)

    carats = {lot.pk: c for lot, c in diamonds_as_of(day)}
    lots = [d for d in DiamondLot.objects.active() if not (_local_day(d.created_at) and _local_day(d.created_at) > day)]
    diamond_rows = []
    for row, lot in zip(DiamondLotSerializer(lots, many=True).data, lots):
        c = float(carats.get(lot.pk, 0))
        row = {**row, "availableCarats": c}
        if c > 0 and row.get("status") in ("EXHAUSTED", "RETURNED_TO_SUPPLIER"):
            row["status"] = "IN_STOCK"
        diamond_rows.append(row)

    from core.services.rates import get_rates_dict

    rates_now = get_rates_dict()
    gold_24k = float(rates_now.get("gold24k") or 0)
    silver_fine = float(rates_now.get("silver") or 0)
    silver_ids = {b.pk for b in bars if (b.metal or "GOLD") == "SILVER"}
    avail_j = [r for p, r in zip(pieces, jewellery_rows) if p.pk in in_stock]
    avail_pieces = [p for p in pieces if p.pk in in_stock]
    cost = sum(float(p.cost_price or 0) for p in avail_pieces)
    bullion_value = sum(float(grams.get(b.pk, 0)) * float(b.purity_percentage or 99.9) / 100 * gold_24k
                        for b in bars if b.pk not in silver_ids)
    silver_value = sum(float(grams.get(b.pk, 0)) * float(b.purity_percentage or 99.9) / 100 * silver_fine
                       for b in bars if b.pk in silver_ids)
    diamond_value = sum(round(float(carats.get(d.pk, 0)) * float(d.rate_per_carat or 0)) for d in lots)
    overview = {
        "asOf": day.isoformat(),
        "totalJewelleryCount": len(avail_j),
        "soldJewelleryCount": len(pieces) - len(avail_j),
        "totalJewelleryGrossWt": round(sum(float(p.gross_weight_grams or 0) for p in avail_pieces), 3),
        "totalJewelleryNetWt": round(sum(float(p.net_weight_grams or 0) for p in avail_pieces), 3),
        "totalJewelleryDiamondCts": round(sum(float(p.diamond_carats or 0) for p in avail_pieces), 3),
        "scrapGoldPendingRefiningGrams": 0,
        "totalJewelleryCostValuation": round(cost, 2),
        "totalJewelleryTagValuation": round(sum(float(p.selling_price or 0) for p in avail_pieces)),
        "totalBullionGrams": round(sum(float(g) for pk, g in grams.items() if pk not in silver_ids), 3),
        "totalBullionValuation": round(bullion_value, 2),
        "totalSilverBullionGrams": round(sum(float(g) for pk, g in grams.items() if pk in silver_ids), 3),
        "totalSilverBullionValuation": round(silver_value, 2),
        "totalLooseDiamondCarats": round(sum(float(c) for c in carats.values()), 3),
        "totalLooseDiamondPieces": sum(int(d.available_pieces or 0) for d in lots if d.pk in carats),
        "totalDiamondValuation": round(diamond_value, 2),
        "grandTotalVaultValuation": round(cost + bullion_value + silver_value + diamond_value, 2),
        "categoryBreakdown": [],
    }
    return {"overview": overview, "jewellery": jewellery_rows, "bullion": bullion_rows, "diamonds": diamond_rows}


# ---------------------------------------------------------------- orders ----

# Order stages, latest first, with where each one's time is saved.
_ORDER_STAGES = (
    ("COMPLETED_INVOICED", lambda w: w.get("invoicedAt")),
    ("SHIPPED", lambda w: (w.get("shippingData") or {}).get("shippedAt")),
    ("DELIVERED", lambda w: (w.get("deliveryData") or {}).get("deliveredAt")),
    ("IN_STOCK", lambda w: (w.get("stockData") or {}).get("inwardAt")),
    ("FACTORY_RECEIVED", lambda w: (w.get("factoryData") or {}).get("receivedAt")),
    ("IN_FACTORY_PRODUCTION", lambda w: (w.get("factoryData") or {}).get("issuedAt")),
)


def _stamp_day(value):
    """Local day of a saved ISO time ('2026-12-07T14:55:18Z')."""
    from datetime import datetime

    from django.utils import timezone

    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return _day_of(text)
    return timezone.localtime(moment).date() if timezone.is_aware(moment) else moment.date()


def order_status_as_of(order, day, billed_day=None):
    """The order's stage at the end of `day` (from the times each stage was saved).
    billed_day: date of the order's bill, for orders billed before invoicedAt was saved."""
    workflow = order.workflow or {}
    if billed_day and billed_day <= day:
        return "COMPLETED_INVOICED"
    for status, read in _ORDER_STAGES:
        stamp = _stamp_day(read(workflow))
        if stamp and stamp <= day:
            return status
    # No saved time for a later stage: if the order is still at an early stage, keep it.
    if order.status in ("BOOKED", "ORDER_BOOKED", "QUOTED", "CANCELLED"):
        return order.status
    return "BOOKED"


def booked_on(order):
    return _day_of(order.order_date) or _local_day(order.created_at)
