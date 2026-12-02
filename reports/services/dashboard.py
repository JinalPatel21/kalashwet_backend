from accounting.models import BusinessLoan, Expense, OldGoldVoucher
from billing.models import TaxInvoice
from core.base import now_iso
from core.services.rates import get_rates_dict
from designs.models import CustomDesignRequest, Design
from inventory.models import BullionStock, DiamondLot, JewelleryStock
from karigar.models import PartyAccount, PartyLedgerEntry
from orders.models import JobCard, ManufacturingOrder


def _parse_range(params):
    return (params or {}).get("startDate"), (params or {}).get("endDate")


def _in_range(date_str, start_date, end_date):
    value = str(date_str or "")[:10]
    if start_date and value and value < start_date:
        return False
    if end_date and value and value > end_date:
        return False
    return True


def _effective_revenue(invoices, orders, start_date, end_date):
    inv_total = sum(
        float(inv.total_amount)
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


def build_profit_loss(query=None):
    start_date, end_date = _parse_range(query)
    orders = list(ManufacturingOrder.objects.active())
    invoices = list(TaxInvoice.objects.active())
    expenses = list(Expense.objects.active())
    old_gold = list(OldGoldVoucher.objects.active())

    revenue = _effective_revenue(invoices, orders, start_date, end_date)
    cogs = sum(
        float(o.cost_amount)
        for o in orders
        if o.status != "CANCELLED" and _in_range(o.order_date, start_date, end_date)
    )
    operating_expenses = sum(
        float(e.amount)
        for e in expenses
        if _in_range(e.expense_date, start_date, end_date)
    )
    old_gold_purchases = sum(
        float(v.total_valuation_amount)
        for v in old_gold
        if _in_range(v.voucher_date, start_date, end_date)
    )

    gross_profit = revenue - cogs
    net_profit = gross_profit - operating_expenses
    margin_pct = round((net_profit / revenue * 100.0), 2) if revenue > 0 else 0.0

    expense_by_category = {}
    for e in expenses:
        if not _in_range(e.expense_date, start_date, end_date):
            continue
        cat = e.category or "General"
        expense_by_category[cat] = round(expense_by_category.get(cat, 0.0) + float(e.amount), 2)

    order_margins = []
    for o in orders[:50]:
        if o.status == "CANCELLED":
            continue
        rev = float(o.total_amount)
        cost = float(o.cost_amount)
        profit = rev - cost
        order_margins.append({
            "id": str(o.pk),
            "orderNumber": o.order_number,
            "customerName": o.customer_name,
            "orderDate": o.order_date,
            "revenue": round(rev, 2),
            "cost": round(cost, 2),
            "profit": round(profit, 2),
            "marginPercent": round((profit / rev * 100.0), 2) if rev > 0 else 0.0,
        })

    return {
        "revenue": round(revenue, 2),
        "costOfGoodsSold": round(cogs, 2),
        "grossProfit": round(gross_profit, 2),
        "operatingExpenses": round(operating_expenses, 2),
        "oldGoldPurchases": round(old_gold_purchases, 2),
        "netProfit": round(net_profit, 2),
        "netMarginPercent": margin_pct,
        "expenseByCategory": expense_by_category,
        "orderMargins": order_margins,
    }


def build_dashboard_summary():
    rates = get_rates_dict()
    today = now_iso()[:10]

    orders = list(ManufacturingOrder.objects.active())
    job_cards = list(JobCard.objects.active())
    invoices = list(TaxInvoice.objects.active())
    expenses = list(Expense.objects.active())
    loans = list(BusinessLoan.objects.active())
    jewellery = list(JewelleryStock.objects.active())
    bullion = list(BullionStock.objects.active())
    diamonds = list(DiamondLot.objects.active())
    parties = list(PartyAccount.objects.active())
    ledgers = list(PartyLedgerEntry.objects.active())

    total_revenue = sum(float(i.total_amount) for i in invoices) or sum(
        float(o.total_amount) for o in orders if o.status != "CANCELLED"
    )
    total_receivables = sum(max(0.0, float(o.balance_due)) for o in orders if o.status != "CANCELLED")
    total_expenses = sum(float(e.amount) for e in expenses)
    loan_outstanding = sum(float(l.outstanding_principal) for l in loans if l.status == "ACTIVE")

    in_stock_jewellery = [j for j in jewellery if j.status == "IN_STOCK"]
    inventory_value = (
        sum(float(j.cost_price) for j in in_stock_jewellery)
        + sum(float(b.total_purchase_cost) for b in bullion if b.status == "IN_STOCK")
        + sum(float(d.available_carats) * float(d.rate_per_carat) for d in diamonds)
    )

    karigar_count = sum(1 for p in parties if "KARIGAR" in (p.party_type or "").upper())
    active_job_cards = [jc for jc in job_cards if jc.status not in ("DELIVERED", "COMPLETED", "CANCELLED")]

    stage_counts = {}
    for jc in active_job_cards:
        stage_counts[jc.status] = stage_counts.get(jc.status, 0) + 1

    today_sales = sum(float(i.total_amount) for i in invoices if (i.invoice_date or "")[:10] == today)

    return {
        "kpis": {
            "totalOrders": len(orders),
            "activeJobCards": len(active_job_cards),
            "totalInvoices": len(invoices),
            "totalRevenue": round(total_revenue, 2),
            "todaySales": round(today_sales, 2),
            "totalReceivables": round(total_receivables, 2),
            "totalExpenses": round(total_expenses, 2),
            "loanOutstanding": round(loan_outstanding, 2),
            "inventoryValue": round(inventory_value, 2),
            "jewelleryInStockCount": len(in_stock_jewellery),
            "bullionWeightGrams": round(sum(float(b.weight_grams) for b in bullion if b.status == "IN_STOCK"), 3),
            "diamondAvailableCarats": round(sum(float(d.available_carats) for d in diamonds), 3),
            "karigarCount": karigar_count,
            "designsCount": Design.objects.active().count(),
            "customRequestsCount": CustomDesignRequest.objects.active().count(),
            "ledgerEntriesCount": len(ledgers),
        },
        "rates": rates,
        "stageCounts": stage_counts,
        "recentOrders": [
            {
                "id": str(o.pk),
                "orderNumber": o.order_number,
                "customerName": o.customer_name,
                "status": o.status,
                "totalAmount": float(o.total_amount),
                "orderDate": o.order_date,
            }
            for o in orders[:8]
        ],
        "profitLoss": build_profit_loss(),
    }
