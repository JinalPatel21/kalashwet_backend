from billing.lifecycle import amount_due, credit_note_taxable, credit_note_total
from billing.models import TaxInvoice
from inventory.models import BullionStock, DiamondLot, JewelleryStock
from operations.models import PurchaseReceipt
from accounting.models import Expense, OldGoldVoucher
from reports.services.profit_loss import build_profit_loss
from accounting.services.loans import LOAN_PRINCIPAL_CATEGORY


def _inv_month(inv):
    return (inv.invoice_date or "")[:7] or "Unknown"


def _branch_invoices(query=None):
    invoices = list(TaxInvoice.objects.active())
    branch = str((query or {}).get("branch") or "").strip().lower()
    if branch and branch != "all":
        invoices = [
            inv for inv in invoices
            if str((inv.metadata or {}).get("branchId") or "").strip().lower() == branch
            or branch in str((inv.metadata or {}).get("branchName") or "").strip().lower()
        ]
    return invoices


def _credit_notes(month=None):
    """Credit notes from sales returns on GST bills (GSTR-1 table 9B / CDNR-CDNUR)."""
    from operations.models import SalesReturn

    rows = []
    for ret in SalesReturn.objects.active().order_by("-id"):
        extra = ret.extra or {}
        if not extra.get("creditNoteNumber") or not extra.get("isGstBill"):
            continue
        if month and (ret.return_date or "")[:7] != month:
            continue
        gst = float(extra.get("gstAmount") or 0)
        rows.append({
            "creditNoteNumber": extra["creditNoteNumber"],
            "creditNoteDate": ret.return_date,
            "invoiceNumber": ret.invoice_number,
            "invoiceDate": extra.get("invoiceDate") or "",
            "customerName": ret.customer_name,
            "customerGstin": extra.get("customerGstin") or "",
            "taxableValue": round(float(extra.get("taxableValue") or 0), 2),
            "gstRate": float(extra.get("gstRate") or 0),
            "cgst": round(gst / 2, 2),
            "sgst": round(gst / 2, 2),
            "totalGst": round(gst, 2),
            "noteValue": round(float(ret.refund_amount or 0), 2),
        })
    return rows


def _debit_notes(month=None):
    """Debit notes for goods sent back to suppliers."""
    from operations.models import PurchaseReturn

    rows = []
    for ret in PurchaseReturn.objects.active().order_by("-id"):
        if month and (ret.return_date or "")[:7] != month:
            continue
        gst = float(ret.gst_amount or 0)
        rows.append({
            "debitNoteNumber": ret.debit_note_number, "debitNoteDate": ret.return_date,
            "receiptNumber": ret.receipt_number, "supplierName": ret.supplier_name,
            "supplierGstin": (ret.extra or {}).get("supplierGstin") or "",
            "taxableValue": round(float(ret.taxable_amount or 0), 2),
            "cgst": round(gst / 2, 2), "sgst": round(gst / 2, 2), "totalGst": round(gst, 2),
            "noteValue": round(float(ret.total_amount or 0), 2),
        })
    return rows


def _purchase_due(p):
    from operations.purchase_returns import purchase_due

    return float(purchase_due(p))


def _cancelled_count(month=None):
    qs = TaxInvoice.objects.filter(status="CANCELLED")
    if month:
        qs = qs.filter(invoice_date__startswith=month)
    return qs.count()


def ca_overview(query=None):
    invoices = _branch_invoices(query)
    purchases = list(PurchaseReceipt.objects.active())
    expenses = list(Expense.objects.active())
    old_gold = list(OldGoldVoucher.objects.active())

    # Net of sales returns (credit notes).
    total_sales = sum(float(i.total_amount) - float(credit_note_total(i)) for i in invoices)
    total_taxable = sum(float(i.taxable_amount) - float(credit_note_taxable(i)) for i in invoices)
    output_gst = sum(float(i.gst_amount) for i in invoices) - sum(
        float(credit_note_total(i) - credit_note_taxable(i)) for i in invoices)
    total_purchases = sum(float(p.total_amount) - float((p.extra or {}).get("debitNoteTotal") or 0) for p in purchases)
    total_expenses = sum(float(e.amount) for e in expenses if e.category != LOAN_PRINCIPAL_CATEGORY)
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
    invoices = sorted(_branch_invoices(query), key=lambda inv: ((inv.invoice_date or ""), inv.pk), reverse=True)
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

    credit_notes = _credit_notes(month_filter)
    cn_taxable = round(sum(r["taxableValue"] for r in credit_notes), 2)
    cn_gst = round(sum(r["totalGst"] for r in credit_notes), 2)
    return {
        "b2b": b2b,
        "b2c": b2c,
        "creditNotes": credit_notes,
        "summary": {
            "creditNoteCount": len(credit_notes),
            "creditNoteTaxable": cn_taxable,
            "creditNoteGst": cn_gst,
            "cancelledInvoiceCount": _cancelled_count(month_filter),
            "b2bCount": len(b2b),
            "b2cCount": len(b2c),
            "totalTaxable": round(sum(r["taxableValue"] for r in b2b + b2c), 2),
            "totalGst": round(sum(r["totalGst"] for r in b2b + b2c), 2),
            "totalInvoiceValue": round(sum(r["invoiceValue"] for r in b2b + b2c), 2),
        },
    }


def gstr3b_report(query=None):
    invoices = _branch_invoices(query)
    purchases = list(PurchaseReceipt.objects.active())
    month_filter = (query or {}).get("month")

    if month_filter:
        invoices = [i for i in invoices if _inv_month(i) == month_filter]
        purchases = [p for p in purchases if (p.receipt_date or "")[:7] == month_filter]

    # Sales returns (credit notes) reduce the tax on outward supplies.
    credit_notes = _credit_notes(month_filter)
    out_taxable = sum(float(i.taxable_amount) for i in invoices) - sum(r["taxableValue"] for r in credit_notes)
    out_gst = sum(float(i.gst_amount) for i in invoices) - sum(r["totalGst"] for r in credit_notes)
    # Input tax credit: the GST on each purchase bill (taxAmount, saved by the
    # purchase screens); only old bills without it fall back to a 3% estimate.
    def _purchase_gst(p):
        extra = p.extra or {}
        for key in ("taxAmount", "gstAmount"):
            if extra.get(key) not in (None, ""):
                return float(extra[key] or 0)
        return float(p.total_amount) * 0.03

    # Debit notes (goods sent back to suppliers) in the month reduce ITC.
    debit_notes = _debit_notes(month_filter)
    in_taxable = sum(float(p.total_amount) - _purchase_gst(p) for p in purchases) - sum(
        r["taxableValue"] for r in debit_notes)
    in_itc = sum(_purchase_gst(p) for p in purchases) - sum(r["totalGst"] for r in debit_notes)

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
        "debitNotes": debit_notes,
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
    pnl = build_profit_loss(query=query)
    summary = pnl.get("summary") or {}
    cogs = summary.get("cogsBreakdown") or {}
    net_op = float(summary.get("netProfit") or 0)
    tax_prov = round(max(0.0, net_op * 0.25), 2)
    return {
        "period": pnl.get("period") or "ALL",
        "tradingAccount": {
            "salesRevenue": float(summary.get("totalRevenue") or 0),
            "customCadFeeRevenue": 0.0,
            "totalRevenue": float(summary.get("totalRevenue") or 0),
            "rawMaterialConsumption": round(float(cogs.get("goldAndWages") or 0) + float(cogs.get("diamonds") or 0), 2),
            "karigarDirectLabour": 0.0,
            "hallmarkDirectFees": float(cogs.get("hallmarking") or 0),
            "directCogs": float(summary.get("totalCogs") or 0),
            "grossProfit": float(summary.get("grossProfit") or 0),
            "gpMarginPercent": float(summary.get("grossMarginPercent") or 0),
        },
        "operatingExpenses": {
            "categories": summary.get("expenseCategoryBreakdown") or {},
            "financeCostInterest": 0.0,
            "totalIndirectExpenses": float(summary.get("operatingExpenses") or 0),
        },
        "netProfit": {
            "netOperatingProfit": net_op,
            "taxProvisionEstimated": tax_prov,
            "netProfitAfterTax": round(net_op - tax_prov, 2),
        },
    }


def ageing_report(query=None):
    from datetime import date
    from karigar.models import PartyLedgerEntry

    today = date.today()
    invoices = list(TaxInvoice.objects.active())
    purchases = list(PurchaseReceipt.objects.active())

    def _bucket_label(days):
        if days <= 30:
            return "0-30"
        if days <= 60:
            return "31-60"
        if days <= 90:
            return "61-90"
        return "90+"

    rec_buckets = {"0-30": 0.0, "31-60": 0.0, "61-90": 0.0, "90+": 0.0}
    pay_buckets = {"0-30": 0.0, "31-60": 0.0, "61-90": 0.0, "90+": 0.0}
    receivable_rows = []
    payable_rows = []

    for inv in invoices:
        bal = float(amount_due(inv))
        if bal <= 0.01:
            continue
        try:
            inv_dt = date.fromisoformat((inv.invoice_date or "")[:10])
            days = max(0, (today - inv_dt).days)
        except ValueError:
            days = 0
        b = _bucket_label(days)
        rec_buckets[b] += bal
        receivable_rows.append({
            "invoiceNumber": inv.invoice_number,
            "customerName": inv.customer_name,
            "date": inv.invoice_date,
            "daysOverdue": days,
            "bucket": b,
            "balanceDue": round(bal, 2),
        })

    for pur in purchases:
        bal = _purchase_due(pur)
        if bal <= 0.01:
            continue
        try:
            pur_dt = date.fromisoformat((pur.receipt_date or "")[:10])
            days = max(0, (today - pur_dt).days)
        except ValueError:
            days = 0
        b = _bucket_label(days)
        pay_buckets[b] += bal
        payable_rows.append({
            "purchaseNumber": pur.receipt_number,
            "supplierName": pur.supplier_name,
            "date": pur.receipt_date,
            "daysOverdue": days,
            "bucket": b,
            "balanceDue": round(bal, 2),
        })

    return {
        "receivablesSummary": {k: round(v, 2) for k, v in rec_buckets.items()},
        "payablesSummary": {k: round(v, 2) for k, v in pay_buckets.items()},
        "receivables": receivable_rows,
        "payables": payable_rows,
    }


def balance_sheet_report(query=None):
    from accounting.models import BusinessLoan
    from karigar.models import PartyLedgerEntry
    from crm.models import CustomerProfile, SchemeEnrollment

    stock = stock_register_report(query)
    inventory_assets = round(stock["jewelleryCostValue"] + stock["bullionValue"] + stock["diamondValue"], 2)

    invoices = list(TaxInvoice.objects.active())
    receivables = round(sum(float(amount_due(i)) for i in invoices), 2)

    cash_entries = list(PartyLedgerEntry.objects.active().filter(payment_mode__icontains="cash"))
    cash_balance = max(0.0, round(
        sum(float(e.amount) for e in cash_entries if e.transaction_type == "CREDIT")
        - sum(float(e.amount) for e in cash_entries if e.transaction_type == "DEBIT"),
        2,
    ))
    bank_entries = list(PartyLedgerEntry.objects.active().exclude(payment_mode__icontains="cash"))
    bank_balance = round(
        sum(float(e.amount) for e in bank_entries if e.transaction_type == "CREDIT")
        - sum(float(e.amount) for e in bank_entries if e.transaction_type == "DEBIT"),
        2,
    )

    purchases = list(PurchaseReceipt.objects.active())
    payables = round(sum(_purchase_due(p) for p in purchases), 2)
    loans = round(sum(float(l.outstanding_principal) for l in BusinessLoan.objects.active()), 2)
    scheme_liability = round(sum(float(s.total_paid_amount) for s in SchemeEnrollment.objects.active().exclude(status="REDEEMED")), 2)
    wallet_liability = round(sum(float(c.wallet_balance) for c in CustomerProfile.objects.active()), 2)

    total_assets = round(inventory_assets + receivables + cash_balance + max(0.0, bank_balance), 2)
    total_liabilities = round(payables + loans + scheme_liability + wallet_liability, 2)
    net_equity = round(total_assets - total_liabilities, 2)

    return {
        "assets": {
            "inventoryValuation": inventory_assets,
            "accountsReceivable": receivables,
            "cashInHand": cash_balance,
            "bankBalances": round(max(0.0, bank_balance), 2),
            "totalAssets": total_assets,
        },
        "liabilitiesAndEquity": {
            "accountsPayable": payables,
            "businessLoansOutstanding": loans,
            "savingSchemeLiability": scheme_liability,
            "customerWalletLiability": wallet_liability,
            "totalLiabilities": total_liabilities,
            "ownersCapitalAndRetainedSurplus": net_equity,
            "totalLiabilitiesAndEquity": round(total_liabilities + net_equity, 2),
        },
    }


def cash_flow_report(query=None):
    invoices = list(TaxInvoice.objects.active())
    purchases = list(PurchaseReceipt.objects.active())
    expenses = list(Expense.objects.active())
    old_gold = list(OldGoldVoucher.objects.active())

    # Money kept: paid less paid back (sales refunds / supplier refunds on debit notes).
    inflows_sales = round(sum(float(i.paid_amount) - float(i.refunded_amount or 0) for i in invoices), 2)
    outflows_purchases = round(sum(float(p.paid_amount) - float((p.extra or {}).get("refundReceived") or 0)
                                   for p in purchases), 2)
    outflows_expenses = round(sum(float(e.amount) for e in expenses), 2)
    outflows_old_gold = round(sum(float(v.total_valuation_amount) for v in old_gold if v.settlement_type == "CASH_PAYOUT"), 2)
    net_operating_cash = round(inflows_sales - outflows_purchases - outflows_expenses - outflows_old_gold, 2)

    return {
        "operatingInflows": {"customerCollections": inflows_sales},
        "operatingOutflows": {
            "supplierPayments": outflows_purchases,
            "operatingExpenses": outflows_expenses,
            "oldGoldCashPayouts": outflows_old_gold,
        },
        "netOperatingCashFlow": net_operating_cash,
    }
