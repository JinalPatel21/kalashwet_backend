"""Slow-moving stock: how long each finished piece has been lying in the shop.

Money sits in pieces that don't sell, so the report groups every piece still in
hand by days since it came into stock and shows the weight and cost held in each group.
"""
from datetime import date

from inventory.models import JewelleryStock

# Pieces that have left the shop (or were melted) are not "lying in stock".
GONE_STATUSES = {"SOLD", "DELIVERED", "RETURNED_TO_SUPPLIER", "EXHAUSTED", "MELTED"}

# Day groups: 0-30, 31-90, 91-180, 181-365, 365+
BUCKET_LIMITS = (30, 90, 180, 365)


def _bucket_labels():
    labels, start = [], 0
    for limit in BUCKET_LIMITS:
        labels.append(f"{start}-{limit}")
        start = limit + 1
    labels.append(f"{BUCKET_LIMITS[-1]}+")
    return labels


def _bucket_for(days, labels):
    for limit, label in zip(BUCKET_LIMITS, labels):
        if days <= limit:
            return label
    return labels[-1]


def _inward_date(piece):
    """The day the piece came into stock: a saved inward/purchase date, else when it was added."""
    extra = piece.extra or {}
    for key in ("inwardDate", "purchaseDate", "receivedDate"):
        raw = str(extra.get(key) or "")[:10]
        try:
            return date.fromisoformat(raw)
        except ValueError:
            continue
    return piece.created_at.date() if piece.created_at else date.today()


def _int(value, default):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def stock_ageing_report(query=None):
    from core.metals import metal_of_purity
    from inventory.services import resolve_purity_percentage

    query = query or {}
    today = date.today()
    slow_days = _int(query.get("slowDays"), 90)  # "slow" means older than this
    category = str(query.get("category") or "").strip().lower()
    labels = _bucket_labels()
    buckets = {label: {"bucket": label, "count": 0, "netWeight": 0.0, "fineWeight": 0.0, "costValue": 0.0,
                       "sellingValue": 0.0} for label in labels}
    by_category = {}
    rows = []
    purity_cache = {}

    pieces = JewelleryStock.objects.active().exclude(status__in=GONE_STATUSES)
    for piece in pieces:
        if category and (piece.category or "").strip().lower() != category:
            continue
        inward = _inward_date(piece)
        days = max(0, (today - inward).days)
        label = _bucket_for(days, labels)
        net = float(piece.net_weight_grams or 0)
        purity_key = piece.gold_purity or ""
        if purity_key not in purity_cache:
            pct = resolve_purity_percentage(purity_key)
            purity_cache[purity_key] = float(pct) / 100 if pct else 0.0
        fine = round(net * purity_cache[purity_key], 3)
        cost = float(piece.cost_price or 0)
        selling = float(piece.selling_price or 0)

        b = buckets[label]
        b["count"] += 1
        b["netWeight"] += net
        b["fineWeight"] += fine
        b["costValue"] += cost
        b["sellingValue"] += selling

        cat_name = piece.category or "Other"
        c = by_category.setdefault(cat_name, {"category": cat_name, "count": 0, "slowCount": 0, "netWeight": 0.0,
                                               "slowCostValue": 0.0, "totalDays": 0})
        c["count"] += 1
        c["netWeight"] += net
        c["totalDays"] += days
        if days > slow_days:
            c["slowCount"] += 1
            c["slowCostValue"] += cost

        rows.append({
            "id": str(piece.pk),
            "sku": piece.sku,
            "tagNumber": piece.tag_number,
            "title": piece.title,
            "category": cat_name,
            "purity": piece.gold_purity,
            "metal": metal_of_purity(piece.gold_purity),
            "status": piece.status,
            "location": piece.location,
            "inwardDate": inward.isoformat(),
            "days": days,
            "bucket": label,
            "isSlow": days > slow_days,
            "netWeight": round(net, 3),
            "fineWeight": fine,
            "costPrice": round(cost, 2),
            "sellingPrice": round(selling, 2),
        })

    rows.sort(key=lambda r: -r["days"])
    bucket_rows = []
    for label in labels:
        b = buckets[label]
        bucket_rows.append({**b, "netWeight": round(b["netWeight"], 3), "fineWeight": round(b["fineWeight"], 3),
                            "costValue": round(b["costValue"], 2), "sellingValue": round(b["sellingValue"], 2)})
    category_rows = sorted(
        ({"category": c["category"], "count": c["count"], "slowCount": c["slowCount"],
          "netWeight": round(c["netWeight"], 3), "slowCostValue": round(c["slowCostValue"], 2),
          "averageDays": round(c["totalDays"] / c["count"]) if c["count"] else 0}
         for c in by_category.values()),
        key=lambda c: (-c["slowCostValue"], -c["averageDays"]),
    )
    slow = [r for r in rows if r["isSlow"]]
    return {
        "asOf": today.isoformat(),
        "slowDays": slow_days,
        "summary": {
            "totalPieces": len(rows),
            "totalCostValue": round(sum(r["costPrice"] for r in rows), 2),
            "slowPieces": len(slow),
            "slowNetWeight": round(sum(r["netWeight"] for r in slow), 3),
            "slowFineWeight": round(sum(r["fineWeight"] for r in slow), 3),
            "slowCostValue": round(sum(r["costPrice"] for r in slow), 2),
            "averageDays": round(sum(r["days"] for r in rows) / len(rows)) if rows else 0,
        },
        "buckets": bucket_rows,
        "categories": category_rows,
        "items": rows,
    }
