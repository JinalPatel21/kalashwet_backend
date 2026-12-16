from datetime import date

from accounting.models import BusinessLoan, Expense, OldGoldVoucher, PartnerTransaction
from accounting.services.partners import partner_dashboard
from accounting.services.rozmel import build_rozmel_summary
from billing.models import TaxInvoice
from core.services.rates import get_rates_dict
from designs.models import Design
from inventory.models import BullionStock, DiamondLot, JewelleryStock
from orders.costing import order_cost_breakdown
from inventory.serializers import (
    BullionStockSerializer,
    DiamondLotSerializer,
    JewelleryStockSerializer,
)
from karigar.models import PartyAccount, PartyLedgerEntry, UpadEntry
from karigar.services.parties import balance_for_party
from orders.models import JobCard, ManufacturingOrder
from orders.utils import order_payload
from accounting.services.loans import LOAN_PRINCIPAL_CATEGORY


def _parse_range(params):
    params = params or {}
    start_date = params.get("startDate")
    end_date = params.get("endDate")
    if start_date or end_date:
        return start_date, end_date
    period = str(params.get("period") or "ALL").upper()
    today_dt = date.today()
    if period == "TODAY":
        iso = today_dt.isoformat()
        return iso, iso
    if period == "THIS_MONTH":
        return today_dt.replace(day=1).isoformat(), f"{today_dt.year:04d}-{today_dt.month:02d}-31"
    if period == "THIS_YEAR":
        fy_start = today_dt.year if today_dt.month >= 4 else today_dt.year - 1
        return f"{fy_start:04d}-04-01", f"{fy_start + 1:04d}-03-31"
    return None, None


def _in_range(date_str, start_date, end_date):
    value = str(date_str or "")[:10]
    if not value and (start_date or end_date):
        return False
    if start_date and value and value < start_date:
        return False
    if end_date and value and value > end_date:
        return False
    return True


def _effective_revenue(invoices, orders, start_date, end_date):
    from billing.lifecycle import credit_note_taxable

    inv_total = sum(
        float(inv.taxable_amount or inv.total_amount or 0) - float(credit_note_taxable(inv))
        for inv in invoices
        if _in_range(inv.invoice_date, start_date, end_date)
    )
    if inv_total > 0:
        return inv_total
    return sum(
        float(o.total_amount)
        for o in orders
        if o.status != "CANCELLED" and _in_range(o.order_date, start_date, end_date)
    )


def _cost_split(total_cost, item_gold_hint=0.0, item_dia_hint=0.0, wages=0.0, hallmarking=0.0, courier=0.0):
    """Split a piece's direct factory cost cleanly into goldAndWages, diamonds, hallmarking, and courier."""
    cost = round(float(total_cost or 0), 2)
    hall = round(min(cost, max(0.0, float(hallmarking or 0))), 2)
    cour = round(min(max(0.0, cost - hall), max(0.0, float(courier or 0))), 2)
    remaining = round(max(0.0, cost - hall - cour), 2)

    gold_hint = max(0.0, float(item_gold_hint or 0))
    dia_hint = max(0.0, float(item_dia_hint or 0))
    fixed_wages = min(remaining, max(0.0, float(wages or 0)))
    material_pool = round(max(0.0, remaining - fixed_wages), 2)

    if dia_hint > 0 and (gold_hint + dia_hint) > 0:
        dia_share = round(material_pool * (dia_hint / (gold_hint + dia_hint)), 2)
    else:
        dia_share = 0.0
    gold_wages = round(max(0.0, remaining - dia_share), 2)
    return {
        "goldAndWages": gold_wages,
        "diamonds": dia_share,
        "hallmarking": hall,
        "courier": cour,
    }


def _line_cost(item):
    """Cost of an invoice line: the stock piece's current cost when the line
    is a piece from stock (so later cost corrections count), else the cost
    saved on the line."""
    stock_id = str(item.get("stockId") or "")
    if stock_id.isdigit():
        piece = JewelleryStock.objects.filter(pk=int(stock_id)).only("cost_price").first()
        if piece is not None and float(piece.cost_price or 0) > 0:
            return float(piece.cost_price)
    return float(item.get("costPrice") or 0)


def _order_sale_and_cost(order, linked_invoice=None):
    meta = order.metadata or {}
    wf = order.workflow or {}
    fd = wf.get("factoryData") or {}
    dd = wf.get("deliveryData") or {}

    if linked_invoice is not None:
        sale_price = float(linked_invoice.taxable_amount or linked_invoice.subtotal or linked_invoice.total_amount or 0)
    else:
        fin = meta.get("financials") or {}
        sale_price = float(order.total_amount or fin.get("totalAmount") or order.subtotal or 0)

    wages = float(fd.get("goldMakingCharges") or 0) + float(fd.get("diamondSettingCharges") or 0)
    hallmarking = float(fd.get("hallmarkFee") or 0)
    courier = float(dd.get("courierCharges") or 0)

    inv_items = (linked_invoice.items or []) if linked_invoice is not None else []
    gold_hint = sum(float(it.get("goldValue") or 0) for it in inv_items if isinstance(it, dict))
    dia_hint = sum(float(it.get("diamondValue") or 0) for it in inv_items if isinstance(it, dict))

    cost = order_cost_breakdown(order)
    direct_cost = cost["total"]
    if cost["source"] == "tracked":
        # Real figures: gold/diamonds at purchase rates plus karigar labour.
        components = {
            "goldAndWages": round(cost["gold"] + cost["making"] + cost["setting"], 2),
            "diamonds": cost["diamonds"],
            "hallmarking": cost["hallmark"],
            "courier": cost["courier"],
        }
    else:
        components = _cost_split(direct_cost, gold_hint, dia_hint, wages, hallmarking, courier)
    return round(sale_price, 2), round(direct_cost, 2), components


def build_profit_loss(query=None):
    start_date, end_date = _parse_range(query)
    period = str((query or {}).get("period") or "ALL").upper()
    branch_filter = str((query or {}).get("branch") or "").strip().lower()

    orders = [o for o in ManufacturingOrder.objects.active() if o.status != "CANCELLED"]
    invoices = list(TaxInvoice.objects.active())
    if branch_filter and branch_filter != "all":
        invoices = [
            inv for inv in invoices
            if str((inv.metadata or {}).get("branchId") or "").strip().lower() == branch_filter
            or branch_filter in str((inv.metadata or {}).get("branchName") or "").strip().lower()
        ]
    expenses = list(Expense.objects.active())
    old_gold = list(OldGoldVoucher.objects.active())
    partner_txs = list(PartnerTransaction.objects.active())
    upad_entries = list(UpadEntry.objects.active())

    orders_by_id = {o.pk: o for o in orders}
    invoices_by_order = {}
    for inv in invoices:
        if inv.order_id and inv.order_id not in invoices_by_order:
            invoices_by_order[inv.order_id] = inv

    invoice_breakdown = []
    inv_cogs_totals = {"goldAndWages": 0.0, "diamonds": 0.0, "hallmarking": 0.0, "courier": 0.0}
    invoiced_order_ids = set()

    for inv in invoices:
        if not _in_range(inv.invoice_date, start_date, end_date):
            continue
        meta = inv.metadata or {}
        items = [it for it in (inv.items or []) if isinstance(it, dict)]
        from billing.lifecycle import credit_note_taxable, credit_note_total

        # Returned items are no longer sold: take them off price and cost alike.
        full_price = float(inv.taxable_amount or inv.subtotal or inv.total_amount or 0)
        returned = float(credit_note_taxable(inv))
        kept_share = max(0.0, (full_price - returned) / full_price) if full_price > 0 else 1.0
        sale_price = round(full_price - returned, 2)
        grand_total = round(float(inv.total_amount or 0) - float(credit_note_total(inv)), 2)
        linked_order = orders_by_id.get(inv.order_id)

        if linked_order is not None:
            invoiced_order_ids.add(linked_order.pk)
            _, direct_cost, split = _order_sale_and_cost(linked_order, linked_invoice=inv)
        else:
            gold_hint = sum(float(it.get("goldValue") or 0) for it in items)
            dia_hint = sum(float(it.get("diamondValue") or 0) for it in items)
            wages_hint = sum(float(it.get("makingCharges") or 0) for it in items)
            explicit_cost = float(meta.get("directCost") or sum(_line_cost(it) for it in items))
            direct_cost = round(explicit_cost, 2)
            split = _cost_split(direct_cost, gold_hint, dia_hint, wages_hint, 0.0, 0.0)

        if kept_share < 1.0:
            direct_cost = round(direct_cost * kept_share, 2)
            split = {key: round(value * kept_share, 2) if isinstance(value, (int, float)) else value
                     for key, value in split.items()}
        for key in inv_cogs_totals:
            inv_cogs_totals[key] = round(inv_cogs_totals[key] + split[key], 2)

        profit = round(sale_price - direct_cost, 2)
        margin_pct = round((profit / sale_price * 100.0), 2) if sale_price > 0 else 0.0
        inv_type = meta.get("invoiceType") or ("TAX_INVOICE" if float(inv.gst_rate or 0) > 0 else "NON_GST_MEMO")
        party_type = meta.get("partyType") or (meta.get("customer") or {}).get("partyType") or (
            "B2B" if (inv.customer_gstin or "").strip() and inv.customer_gstin != "URP" else "B2C"
        )
        items_summary = ", ".join(
            str(it.get("title") or it.get("description") or it.get("sku") or "Fine Jewellery Piece")
            for it in items
        ) or "Fine Jewellery Piece"

        invoice_breakdown.append({
            "id": str(inv.pk),
            "invoiceNumber": inv.invoice_number,
            "invoiceType": inv_type,
            "date": inv.invoice_date,
            "itemsSummary": items_summary,
            "itemsCount": len(items) or 1,
            "customerName": inv.customer_name or "Walk-in Client",
            "partyType": party_type,
            "salePrice": sale_price,
            "grandTotal": grand_total,
            "directCost": direct_cost,
            "costBreakdown": {
                "gold": split["goldAndWages"],
                "diamond": split["diamonds"],
            },
            "profit": profit,
            "marginPercent": margin_pct,
            "shippingStatus": inv.shipment_status or meta.get("shippingStatus") or "READY_TO_SHIP",
            "shippingData": {
                "trackingNumber": inv.tracking_number or "",
                "courierPartner": inv.courier or "",
            },
        })

    order_breakdown = []
    for o in orders:
        if not _in_range(o.order_date, start_date, end_date):
            continue
        linked_inv = invoices_by_order.get(o.pk)
        sale_price, direct_cost, components = _order_sale_and_cost(o, linked_invoice=linked_inv)
        profit = round(sale_price - direct_cost, 2)
        margin_pct = round((profit / sale_price * 100.0), 2) if sale_price > 0 else 0.0
        order_breakdown.append({
            "id": str(o.pk),
            "orderNumber": o.order_number,
            "date": o.order_date,
            "title": o.title or "Custom Studio Jewellery",
            "designNumber": o.design_number or "CUSTOM",
            "customerName": o.customer_name or "Walk-in Client",
            "salePrice": sale_price,
            "directCost": direct_cost,
            "costComponents": components,
            "costDetail": order_cost_breakdown(o),
            "profit": profit,
            "marginPercent": margin_pct,
        })

    if invoice_breakdown:
        total_revenue = round(sum(row["salePrice"] for row in invoice_breakdown), 2)
        total_cogs = round(sum(row["directCost"] for row in invoice_breakdown), 2)
        cogs_breakdown = inv_cogs_totals
    else:
        total_revenue = round(sum(row["salePrice"] for row in order_breakdown), 2)
        total_cogs = round(sum(row["directCost"] for row in order_breakdown), 2)
        cogs_breakdown = {
            key: round(sum(row["costComponents"][key] for row in order_breakdown), 2)
            for key in ("goldAndWages", "diamonds", "hallmarking", "courier")
        }

    gross_profit = round(total_revenue - total_cogs, 2)
    gross_margin_pct = round((gross_profit / total_revenue * 100.0), 2) if total_revenue > 0 else 0.0

    expense_category_breakdown = {}
    operating_expenses = 0.0
    for e in expenses:
        if not _in_range(e.expense_date, start_date, end_date):
            continue
        if e.category == LOAN_PRINCIPAL_CATEGORY:
            continue  # repaying a loan is not a cost
        amt = float(e.amount or 0)
        operating_expenses += amt
        cat = e.category or "General"
        expense_category_breakdown[cat] = round(expense_category_breakdown.get(cat, 0.0) + amt, 2)
    operating_expenses = round(operating_expenses, 2)

    old_gold_purchases = round(
        sum(float(v.total_valuation_amount or 0) for v in old_gold if _in_range(v.voucher_date, start_date, end_date)),
        2,
    )

    net_profit = round(gross_profit - operating_expenses, 2)
    net_margin_pct = round((net_profit / total_revenue * 100.0), 2) if total_revenue > 0 else 0.0

    partner_drawings = sum(
        float(p.amount or 0)
        for p in partner_txs
        if p.tx_type == "COMPANY_UPAD" and _in_range(p.tx_date, start_date, end_date)
    )
    staff_advances = 0.0
    for u in upad_entries:
        if not _in_range(u.entry_date, start_date, end_date):
            continue
        amt = float(u.amount or 0)
        if u.upad_type == "PARTNER_DRAWINGS" or u.person_type == "PARTNER":
            if not u.partner_transaction_id:
                partner_drawings += amt
        else:
            staff_advances += amt
    partner_drawings = round(partner_drawings, 2)
    staff_advances = round(staff_advances, 2)
    retained_surplus = round(net_profit - partner_drawings, 2)

    return {
        "period": period,
        "summary": {
            "totalRevenue": total_revenue,
            "totalCogs": total_cogs,
            "cogsBreakdown": cogs_breakdown,
            "grossProfit": gross_profit,
            "grossMarginPercent": gross_margin_pct,
            "operatingExpenses": operating_expenses,
            "expenseCategoryBreakdown": expense_category_breakdown,
            "netProfit": net_profit,
            "netMarginPercent": net_margin_pct,
            "partnerDrawings": partner_drawings,
            "staffAdvances": staff_advances,
            "retainedBusinessSurplus": retained_surplus,
            "oldGoldPurchases": old_gold_purchases,
        },
        "invoiceBreakdown": invoice_breakdown,
        "orderBreakdown": order_breakdown,
        "revenue": total_revenue,
        "costOfGoodsSold": total_cogs,
        "grossProfit": gross_profit,
        "operatingExpenses": operating_expenses,
        "netProfit": net_profit,
        "netMarginPercent": net_margin_pct,
    }


def _enrich_jewellery_row(row):
    return {
        **row,
        "purity": row.get("goldPurity") or "18K",
    }


def _enrich_bullion_row(row, default_gold_24k, default_silver_rate=0):
    wt = float(row.get("weightGrams") or 0)
    is_silver = (row.get("metal") or "GOLD") == "SILVER"
    purity = float(row.get("purityPercentage") or 99.9)
    fallback_rate = (float(default_silver_rate or 0) * purity / 100.0) if is_silver else float(default_gold_24k or 0)
    rate = float(row.get("ratePerGram") or fallback_rate or 0)
    return {
        **row,
        "ratePerGram": rate,
        "supplier": row.get("supplierName") or "Bullion Supplier",
        "estimatedValue": round(wt * rate, 2),
    }


def _enrich_diamond_row(row):
    cts = float(row.get("availableCarats") or 0)
    rate = float(row.get("ratePerCarat") or 0)
    return {
        **row,
        "diamondType": row.get("classification") or "Lab-Grown CVD",
        "totalLotValue": round(cts * rate, 2),
    }


def _view_date(value):
    """The day the dashboard shows: a valid past date, else today."""
    real_today = date.today()
    try:
        chosen = date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return real_today
    return min(chosen, real_today)


def build_dashboard_summary(on_date=None):
    """Dashboard for one day (default today). Day figures - cash in/out,
    orders due, gold issued/returned, daybook entries - follow the chosen
    day. For a past day, stock, receivables and karigar gold are rebuilt as
    they stood at the end of that day (reports/services/as_of.py)."""
    from reports.services import as_of

    rates = get_rates_dict()
    today_dt = _view_date(on_date)
    today_str = today_dt.isoformat()
    today_formatted = today_dt.strftime("%A, %B ") + str(today_dt.day) + today_dt.strftime(", %Y")
    past_day = as_of.parse_day(today_str)

    orders = [o for o in ManufacturingOrder.objects.active() if o.status != "CANCELLED"]
    if past_day:
        # Orders booked up to that day, each at the stage it was in at the end of that day.
        orders = [o for o in orders if as_of.booked_on(o) <= past_day]
        bill_days = {}
        for inv in TaxInvoice.objects.active().exclude(order_id=None):
            day = as_of._day_of(inv.invoice_date)
            if day and (inv.order_id not in bill_days or day < bill_days[inv.order_id]):
                bill_days[inv.order_id] = day
        for o in orders:
            o.status = as_of.order_status_as_of(o, past_day, bill_days.get(o.pk))
    job_cards = list(JobCard.objects.active())
    invoices = list(TaxInvoice.objects.active())
    # Past day: that day's expenses only.
    expenses = list(Expense.objects.active().filter(expense_date=today_dt) if past_day
                    else Expense.objects.active().filter(expense_date__lte=today_dt))
    loans = list(BusinessLoan.objects.active())
    if past_day:
        jewellery = as_of.jewellery_as_of(past_day)
        in_stock_pks = {j.pk for j in jewellery}
        by_id, by_tag, by_number = as_of._sold_dates()
        sold_jewellery = []
        for piece in JewelleryStock.objects.active():
            if piece.pk in in_stock_pks or piece.status not in ("SOLD", "DELIVERED"):
                continue
            extra = piece.extra or {}
            sold_dt = (by_number.get(str(extra.get("invoiceNumber") or "")) or as_of._day_of(extra.get("soldAt"))
                       or by_id.get(piece.pk) or by_tag.get(str(piece.tag_number or "").upper())
                       or as_of._local_day(piece.updated_at))
            if sold_dt and sold_dt <= past_day:
                sold_jewellery.append(piece)
        bullion_qty = as_of.bullion_as_of(past_day)
        diamond_qty = as_of.diamonds_as_of(past_day)
        # Same objects with that day's grams / carats, so the code below reads them as usual.
        for bar, grams in bullion_qty:
            bar.weight_grams = grams
        for lot, carats in diamond_qty:
            lot.available_carats = carats
        bullion = [bar for bar, _ in bullion_qty]
        diamonds = [lot for lot, _ in diamond_qty]
    else:
        jewellery = [j for j in JewelleryStock.objects.active() if j.status in ("IN_STOCK", "ON_DISPLAY")]
        sold_jewellery = [j for j in JewelleryStock.objects.active() if j.status in ("SOLD", "DELIVERED")]
        bullion = [b for b in BullionStock.objects.active() if b.status == "IN_STOCK" and float(b.weight_grams or 0) > 0]
        diamonds = [d for d in DiamondLot.objects.active() if d.status != "EXHAUSTED" and float(d.available_carats or 0) > 0]
    parties = list(PartyAccount.objects.active())
    ledgers = list(PartyLedgerEntry.objects.active())

    # Rozmel / cashbook live totals for today
    rozmel = build_rozmel_summary(today_str)
    bal = rozmel.get("balances") or {}
    today_inward = float((bal.get("todayInward") or {}).get("total") or 0)
    today_outward = float((bal.get("todayOutward") or {}).get("total") or 0)
    today_net = float(bal.get("netDayMovement") or (today_inward - today_outward))
    drawer_cash = float((bal.get("closing") or {}).get("cash") or 0)

    # Order pipeline stage breakdown
    in_prod_statuses = {"BOOKED", "ORDER_BOOKED", "IN_FACTORY_PRODUCTION", "IN_PRODUCTION", "FACTORY_RECEIVED", "QC_PENDING"}
    ready_statuses = {"IN_STOCK", "READY_FOR_DELIVERY", "READY"}
    completed_statuses = {"DELIVERED", "COMPLETED_INVOICED", "SHIPPED"}
    in_production_count = sum(1 for o in orders if o.status in in_prod_statuses)
    ready_count = sum(1 for o in orders if o.status in ready_statuses)
    completed_count = sum(1 for o in orders if o.status in completed_statuses)
    completed_today_count = sum(
        1 for o in orders
        if o.status in completed_statuses and (
            str(
                (o.workflow or {}).get("deliveryData", {}).get("deliveryDate")
                or (o.workflow or {}).get("invoicedAt")
                or (o.workflow or {}).get("deliveredAt")
                or o.updated_at.date().isoformat()
            )[:10] == today_str
        )
    )
    due_today_count = sum(
        1 for o in orders
        if (str((o.metadata or {}).get("deliveryDate") or o.order_date or "")[:10] == today_str)
        and o.status not in completed_statuses
    )

    # Karigar gold & silver custody + today's workshop movement
    karigar_parties = [p for p in parties if "KARIGAR" in (p.party_type or "").upper()]
    karigar_balances = [balance_for_party(p) for p in karigar_parties]
    total_gold_with_karigars = round(sum(abs(b["gold"]) for b in karigar_balances if b["gold"] != 0), 3)
    total_silver_with_karigars = round(sum(abs(b.get("silver", 0)) for b in karigar_balances if b.get("silver")), 3)
    gold_issued_today = round(
        sum(
            float(row.gold_weight_grams or 0)
            for row in ledgers
            if str(row.entry_date or "")[:10] == today_str and row.category == "GOLD_ISSUE" and (row.metal or "GOLD") == "GOLD"
        ),
        3,
    )
    gold_returned_today = round(
        sum(
            float(row.finished_weight_grams or 0) + float(row.scrap_weight_grams or 0)
            + float((row.extra or {}).get("unusedGoldGrams") or 0)
            for row in ledgers
            if str(row.entry_date or "")[:10] == today_str and row.category == "GOLD_RETURN" and (row.metal or "GOLD") == "GOLD"
        ),
        3,
    )
    silver_issued_today = round(
        sum(
            float(row.gold_weight_grams or 0)
            for row in ledgers
            if str(row.entry_date or "")[:10] == today_str and row.category == "GOLD_ISSUE" and (row.metal or "") == "SILVER"
        ),
        3,
    )
    silver_returned_today = round(
        sum(
            float(row.finished_weight_grams or 0) + float(row.scrap_weight_grams or 0)
            + float((row.extra or {}).get("unusedGoldGrams") or 0)
            for row in ledgers
            if str(row.entry_date or "")[:10] == today_str and row.category == "GOLD_RETURN" and (row.metal or "") == "SILVER"
        ),
        3,
    )

    from billing.lifecycle import amount_due

    # Customer receivables across orders + standalone unpaid/partial invoices
    # A billed order is owed through its bill (payments, returns and
    # cancellations are recorded on the bill, not the order), so count the
    # bill; only orders not billed yet count their own balance.
    from billing.lifecycle import is_cancelled

    billed_order_ids = set(TaxInvoice.objects.exclude(order_id=None).values_list("order_id", flat=True))
    order_receivables = sum(max(0.0, float(o.balance_due or 0)) for o in orders if o.pk not in billed_order_ids)
    standalone_inv_receivables = sum(float(amount_due(inv)) for inv in invoices if not is_cancelled(inv))
    total_customer_receivables = round(order_receivables + standalone_inv_receivables, 2)
    if past_day:
        total_customer_receivables = round(float(as_of.receivables_as_of(past_day)["total"]), 2)
        total_gold_with_karigars, _ = as_of.karigar_gold_as_of(past_day)
        total_silver_with_karigars = round(
            sum(abs(balance_for_party(p, up_to=today_str).get("silver", 0)) for p in karigar_parties),
            3,
        )

    # Stock valuations & aggregates
    total_jewellery_net_wt = round(sum(float(j.net_weight_grams or 0) for j in jewellery), 3)
    total_jewellery_dia_cts = round(sum(float(j.diamond_carats or 0) for j in jewellery), 3)
    total_jewellery_val = round(
        sum(float(j.selling_price or j.cost_price or 0) for j in jewellery),
        2,
    )
    sold_jewellery_net_wt = round(sum(float(j.net_weight_grams or 0) for j in sold_jewellery), 3)
    sold_jewellery_val = round(
        sum(float(j.selling_price or j.cost_price or 0) for j in sold_jewellery),
        2,
    )

    gold_24k = float(rates.get("gold24k") or 0)
    # Gold bullion as before; silver bullion has its own totals.
    silver_bars = [b for b in bullion if (b.metal or "GOLD") == "SILVER"]
    gold_bars = [b for b in bullion if (b.metal or "GOLD") != "SILVER"]
    total_bullion_grams = round(sum(float(b.weight_grams or 0) for b in gold_bars), 3)
    total_bullion_val = round(
        sum(float(b.weight_grams or 0) * (float(b.rate_per_gram or 0) or gold_24k) for b in gold_bars),
        2,
    )
    silver_fine = float(rates.get("silver") or 0)
    total_silver_grams = round(sum(float(b.weight_grams or 0) for b in silver_bars), 3)
    total_silver_val = round(
        sum(float(b.weight_grams or 0) * (float(b.rate_per_gram or 0)
                                          or silver_fine * float(b.purity_percentage or 99.9) / 100) for b in silver_bars),
        2,
    )

    total_diamond_carats = round(sum(float(d.available_carats or 0) for d in diamonds), 3)
    total_diamond_pieces = sum(int(d.available_pieces or 0) for d in diamonds)
    total_diamond_val = round(
        sum(float(d.available_carats or 0) * float(d.rate_per_carat or 0) for d in diamonds),
        2,
    )
    grand_total_stock_val = round(total_jewellery_val + total_bullion_val + total_silver_val + total_diamond_val, 2)

    # Partner standing
    partner_info = partner_dashboard(up_to=today_str if past_day else None).get("summary") or {}
    p1_collected = float((partner_info.get("partner1") or {}).get("heldInPersonalAccount") or 0)
    p2_collected = float((partner_info.get("partner2") or {}).get("heldInPersonalAccount") or 0)

    # Recent transactions for today
    today_transactions = [
        {
            "id": str(row.get("id") or ""),
            "partyName": row.get("accountName") or "Counter Client",
            "transactionType": "CREDIT" if row.get("type") == "AAVAK_CREDIT" else "DEBIT",
            "category": row.get("category") or "General",
            "paymentMode": row.get("paymentMode") or "Cash",
            "amount": float(row.get("amount") or 0),
        }
        for row in (rozmel.get("combinedFeed") or [])[:15]
    ]

    # Orders booked and bills made on the chosen day (today, or the picked day)
    from billing.lifecycle import credit_note_taxable

    day_orders = [o for o in orders if as_of.booked_on(o) == today_dt]
    day_bills = [inv for inv in invoices if str(inv.invoice_date or "")[:10] == today_str and not is_cancelled(inv)]
    day_summary = {
        "ordersBooked": len(day_orders),
        "ordersValue": round(sum(float(o.total_amount or 0) for o in day_orders), 2),
        "bills": len(day_bills),
        "billsTotal": round(sum(float(inv.total_amount or 0) for inv in day_bills), 2),
        # Sales before GST, less returns (same as the Profit & Loss revenue)
        "revenue": round(sum(float(inv.taxable_amount or inv.total_amount or 0) - float(credit_note_taxable(inv))
                             for inv in day_bills), 2),
    }

    # Sales for each of the 30 days up to the chosen day: before GST, less returns
    # (the same figure as "revenue" above and in Profit & Loss).
    from datetime import timedelta

    live_bills = [inv for inv in invoices if not is_cancelled(inv)]
    trend = {}
    for back in range(29, -1, -1):
        key = (today_dt - timedelta(days=back)).isoformat()
        trend[key] = {"date": key, "sales": 0.0, "bills": 0, "orders": 0, "ordersValue": 0.0}
    for inv in live_bills:
        row = trend.get(str(inv.invoice_date or "")[:10])
        if row is not None:
            row["sales"] += float(inv.taxable_amount or inv.total_amount or 0) - float(credit_note_taxable(inv))
            row["bills"] += 1
    for o in orders:
        booked = as_of.booked_on(o)
        row = trend.get(booked.isoformat()) if booked else None
        if row is not None:
            row["orders"] += 1
            row["ordersValue"] += float(o.total_amount or 0)
    sales_trend = [{**row, "sales": round(row["sales"], 2), "ordersValue": round(row["ordersValue"], 2)}
                   for row in trend.values()]

    # Item types sold in the chosen day's month, by bill value (largest first).
    month_key = today_str[:7]
    by_category = {}
    for inv in live_bills:
        if str(inv.invoice_date or "")[:7] != month_key:
            continue
        for item in inv.items or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("category") or "").strip() or "Other"
            row = by_category.setdefault(name, {"category": name, "value": 0.0, "pieces": 0})
            row["value"] += float(item.get("totalAmount") or 0)
            row["pieces"] += 1
    top_categories = sorted(
        ({**row, "value": round(row["value"], 2)} for row in by_category.values()),
        key=lambda row: row["value"],
        reverse=True,
    )[:6]

    recent_orders = []
    for o in (day_orders if past_day else orders)[:8]:
        payload = order_payload(o)
        if not isinstance(payload.get("financials"), dict):
            payload["financials"] = {"totalAmount": float(o.total_amount or 0), "advancePaid": float(o.paid_amount or 0)}
        recent_orders.append(payload)

    recent_diamonds = [_enrich_diamond_row(r) for r in DiamondLotSerializer(diamonds[:10], many=True).data]
    recent_jewellery = [_enrich_jewellery_row(r) for r in JewelleryStockSerializer(jewellery[:10], many=True).data]
    recent_sold_jewellery = [_enrich_jewellery_row(r) for r in JewelleryStockSerializer(sold_jewellery[:15], many=True).data]
    recent_bullion = [_enrich_bullion_row(r, gold_24k, silver_fine) for r in BullionStockSerializer(bullion[:10], many=True).data]
    recent_gold_bullion = [_enrich_bullion_row(r, gold_24k, silver_fine) for r in BullionStockSerializer(gold_bars[:10], many=True).data]
    recent_silver_bullion = [_enrich_bullion_row(r, gold_24k, silver_fine) for r in BullionStockSerializer(silver_bars[:10], many=True).data]

    active_job_cards = [jc for jc in job_cards if jc.status not in ("DELIVERED", "COMPLETED", "CANCELLED")]
    designs_count = Design.objects.active().count()

    return {
        "today": {
            "date": today_str,
            "formatted": today_formatted,
            "isPastDate": today_dt < date.today(),
            "cashFlow": {
                "inflow": today_inward,
                "outflow": today_outward,
                "net": today_net,
                "currentDrawer": drawer_cash,
            },
            "orders": {
                "inProductionCount": in_production_count,
                "readyForDeliveryCount": ready_count,
                "dueTodayCount": due_today_count,
                "completedCount": completed_count,
                "completedTodayCount": completed_today_count,
            },
            "workshop": {
                "goldIssuedGrams": gold_issued_today,
                "goldReturnedGrams": gold_returned_today,
                "silverIssuedGrams": silver_issued_today,
                "silverReturnedGrams": silver_returned_today,
            },
            "partners": {
                "partner1Collected": p1_collected,
                "partner2Collected": p2_collected,
            },
            "transactions": today_transactions,
            "sales": day_summary,
        },
        # Past day: orders booked on that day only.
        "totalOrders": len(day_orders) if past_day else len(orders),
        "activeJobs": len(active_job_cards),
        "totalKarigars": len(karigar_parties),
        "totalGoldWithKarigarsGrams": total_gold_with_karigars,
        "totalSilverWithKarigarsGrams": total_silver_with_karigars,
        "totalCustomerReceivables": total_customer_receivables,
        "totalDesigns": designs_count,
        "recentOrders": recent_orders,
        "salesTrend": sales_trend,
        "topCategories": top_categories,
        "stock": {
            "totalJewelleryCount": len(jewellery),
            "totalJewelleryNetWt": total_jewellery_net_wt,
            "totalJewelleryDiamondCts": total_jewellery_dia_cts,
            "totalJewelleryValuation": total_jewellery_val,
            "soldJewelleryCount": len(sold_jewellery),
            "soldJewelleryNetWt": sold_jewellery_net_wt,
            "soldJewelleryValuation": sold_jewellery_val,
            "totalBullionGrams": total_bullion_grams,
            "totalBullionValuation": total_bullion_val,
            "totalSilverGrams": total_silver_grams,
            "totalSilverValuation": total_silver_val,
            "totalDiamondCarats": total_diamond_carats,
            "totalDiamondPieces": total_diamond_pieces,
            "totalDiamondValuation": total_diamond_val,
            "grandTotalStockValuation": grand_total_stock_val,
            "recentDiamonds": recent_diamonds,
            "recentJewellery": recent_jewellery,
            "recentSoldJewellery": recent_sold_jewellery,
            "recentBullion": recent_bullion,
            "recentGoldBullion": recent_gold_bullion,
            "recentSilverBullion": recent_silver_bullion,
        },
        "rates": rates,
        # Past day: profit of that day only.
        "profitLoss": build_profit_loss({"startDate": today_str, "endDate": today_str}) if past_day else build_profit_loss(),
        "loanOutstanding": round(sum(float(l.outstanding_principal) for l in loans if l.status == "ACTIVE"), 2),
        "totalExpenses": round(sum(float(e.amount) for e in expenses if e.category != LOAN_PRINCIPAL_CATEGORY), 2),
    }
