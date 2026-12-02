from billing.models import TaxInvoice
from inventory.models import BullionStock, DiamondLot, JewelleryStock
from operations.models import PurchaseReceipt
from accounting.models import Expense, OldGoldVoucher
from reports.services.profit_loss import build_profit_loss


def _inv_month(inv):
    return (inv.invoice_date or "")[:7] or "Unknown"


def ca_overview(query=None):
    invoices = list(TaxInvoice.objects.active())
    purchases = list(PurchaseReceipt.objects.active())
    expenses = list(Expense.objects.active())
    old_gold = list(OldGoldVoucher.objects.active())

    total_sales = sum(float(i.total_amount) for i in invoices)
    total_taxable = sum(float(i.taxable_amount) for i in invoices)
    output_gst = sum(float(i.gst_amount) for i in invoices)
    total_purchases = sum(float(p.total_amount) for p in purchases)
    total_expenses = sum(float(e.amount) for e in expenses)
    total_old_gold = sum(float(v.total_valuation_amount) for v in old_gold)

    b2b_count = sum(1 for i in invoices if (i.customer_gstin or "").strip())
    b2c_count = len(invoices) - b2b_count

    return {
        "invoiceCount": len(invoices),
        "b2bCount": b2b_count,
        "b2cCount": b2c_count,
        "purchaseCount": len(purchases),
        "totalSales": round(total_sales, 2),
        "totalTaxableValue": round(total_taxable, 2),
        "outputGst": round(output_gst, 2),
        "totalPurchases": round(total_purchases, 2),
        "totalExpenses": round(total_expenses, 2),
        "totalOldGoldPurchases": round(total_old_gold, 2),
    }


def gstr1_report(query=None):
    invoices = list(TaxInvoice.objects.active().order_by("-invoice_date", "-id"))
    month_filter = (query or {}).get("month")
    b2b = []
    b2c = []
    for inv in invoices:
        if month_filter and _inv_month(inv) != month_filter:
            continue
        gst = float(inv.gst_amount)
        taxable = float(inv.taxable_amount)
        row = {
            "id": str(inv.pk),
            "invoiceNumber": inv.invoice_number,
            "invoiceDate": inv.invoice_date,
            "customerName": inv.customer_name,
            "customerGstin": inv.customer_gstin,
            "taxableValue": round(taxable, 2),
            "gstRate": float(inv.gst_rate),
            "cgst": round(gst / 2, 2),
            "sgst": round(gst / 2, 2),
            "igst": 0.0,
            "totalGst": round(gst, 2),
            "invoiceValue": round(float(inv.total_amount), 2),
        }
        if (inv.customer_gstin or "").strip():
            b2b.append(row)
        else:
            b2c.append(row)

    return {
        "b2b": b2b,
        "b2c": b2c,
        "summary": {
            "b2bCount": len(b2b),
            "b2cCount": len(b2c),
            "totalTaxable": round(sum(r["taxableValue"] for r in b2b + b2c), 2),
            "totalGst": round(sum(r["totalGst"] for r in b2b + b2c), 2),
            "totalInvoiceValue": round(sum(r["invoiceValue"] for r in b2b + b2c), 2),
        },
    }


def gstr3b_report(query=None):
    invoices = list(TaxInvoice.objects.active())
    purchases = list(PurchaseReceipt.objects.active())
    month_filter = (query or {}).get("month")

    if month_filter:
        invoices = [i for i in invoices if _inv_month(i) == month_filter]
        purchases = [p for p in purchases if (p.receipt_date or "")[:7] == month_filter]

    out_taxable = sum(float(i.taxable_amount) for i in invoices)
    out_gst = sum(float(i.gst_amount) for i in invoices)
    in_taxable = sum(float(p.total_amount) for p in purchases)
    # Estimate 3% input tax credit on documented jewellery/bullion receipts if not explicit in extra
    in_itc = sum(
        float((p.extra or {}).get("gstAmount", float(p.total_amount) * 0.03))
        for p in purchases
    )

    net_payable = max(0.0, round(out_gst - in_itc, 2))
    return {
        "outwardSupplies": {
            "taxableValue": round(out_taxable, 2),
            "cgst": round(out_gst / 2, 2),
            "sgst": round(out_gst / 2, 2),
            "igst": 0.0,
            "totalTax": round(out_gst, 2),
        },
        "eligibleItc": {
            "purchaseValue": round(in_taxable, 2),
            "cgst": round(in_itc / 2, 2),
            "sgst": round(in_itc / 2, 2),
            "igst": 0.0,
            "totalItc": round(in_itc, 2),
        },
        "netTaxPayable": net_payable,
    }


def stock_register_report(query=None):
    jewellery = list(JewelleryStock.objects.active())
    bullion = list(BullionStock.objects.active())
    diamonds = list(DiamondLot.objects.active())

    return {
        "jewelleryCount": len(jewellery),
        "jewelleryGrossWeight": round(sum(float(j.gross_weight_grams) for j in jewellery), 3),
        "jewelleryNetWeight": round(sum(float(j.net_weight_grams) for j in jewellery), 3),
        "jewelleryCostValue": round(sum(float(j.cost_price) for j in jewellery), 2),
        "jewellerySellingValue": round(sum(float(j.selling_price) for j in jewellery), 2),
        "bullionCount": len(bullion),
        "bullionWeight": round(sum(float(b.weight_grams) for b in bullion), 3),
        "bullionFineWeight": round(sum(float(b.fine_weight_grams) for b in bullion), 3),
        "bullionValue": round(sum(float(b.total_purchase_cost) for b in bullion), 2),
        "diamondLotsCount": len(diamonds),
        "diamondTotalCarats": round(sum(float(d.available_carats) for d in diamonds), 3),
        "diamondTotalPieces": sum(int(d.available_pieces) for d in diamonds),
        "diamondValue": round(
            sum(float(d.available_carats) * float(d.rate_per_carat) for d in diamonds), 2
        ),
    }


def ca_profit_loss_report(query=None):
    return build_profit_loss(query=query)
