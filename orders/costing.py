"""What a manufactured piece really cost.

The gold stays the shop's; the factory charges labour. So the cost of an
order is:

    gold      at the purchase rate of the batches issued (net of returns)
  + diamonds  at the purchase rate of the lots issued (only those set)
  + making + setting labour charged by the karigar
  + hallmarking
  (+ courier, for the order's delivery)

A cost typed on the order by hand (cost_amount) wins over the tracked one.
"""
from inventory.services import material_sources


def _num(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def order_cost_breakdown(order, include_courier=True):
    wf = order.workflow or {}
    fd = wf.get("factoryData") or {}
    dd = wf.get("deliveryData") or {}
    making = _num(fd.get("goldMakingCharges"))
    setting = _num(fd.get("diamondSettingCharges"))
    hallmark = _num(fd.get("hallmarkFee"))
    courier = _num(dd.get("courierCharges")) if include_courier else 0.0

    manual = _num(order.cost_amount)
    if manual > 0:
        return {"source": "manual", "gold": 0.0, "diamonds": 0.0, "making": making, "setting": setting,
                "hallmark": hallmark, "courier": courier, "total": round(manual, 2)}

    gold = diamonds = 0.0
    if fd.get("issuedAt") or fd.get("issuedGoldWeight"):
        set_carats = fd.get("returnedDiamondCarats", fd.get("diamondCarats")) if fd.get("receivedAt") else None
        materials = material_sources(order.order_number, diamonds_set_carats=set_carats)
        gold, diamonds = materials["goldCost"], materials["diamondCost"]
    total = round(gold + diamonds + making + setting + hallmark + courier, 2)
    return {"source": "tracked", "gold": round(gold, 2), "diamonds": round(diamonds, 2), "making": making,
            "setting": setting, "hallmark": hallmark, "courier": courier, "total": total}
