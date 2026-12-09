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


def _tax_heads(gst_amount, meta=None, party_gstin="", home_code="24"):
    gst = round(float(gst_amount or 0), 2)
    m = meta if isinstance(meta, dict) else {}
    inter = str(m.get("supplyType") or "").upper() == "INTER_STATE" or float(m.get("igstAmount") or 0) > 0
    if not inter and party_gstin and len(str(party_gstin).strip()) >= 2 and home_code:
        gstin_state = str(party_gstin).strip()[:2]
        if gstin_state.isdigit() and gstin_state != str(home_code)[:2]:
            inter = True
    if inter:
        return 0.0, 0.0, gst
    cgst = round(gst / 2.0, 2)
    return cgst, round(gst - cgst, 2), 0.0


def _credit_notes(month=None):
    """Credit notes from sales returns on GST bills (GSTR-1 table 9B / CDNR-CDNUR)."""
    from billing.totals import home_state_code
    from operations.models import SalesReturn

    home_code = home_state_code()
    rows = []
    for ret in SalesReturn.objects.select_related("invoice").active().order_by("-id"):
        extra = ret.extra or {}
        if not extra.get("creditNoteNumber") or not extra.get("isGstBill"):
            continue
        if month and (ret.return_date or "")[:7] != month:
            continue
        gst = float(extra.get("gstAmount") or 0)
        inv_meta = (ret.invoice.metadata or {}) if ret.invoice_id and ret.invoice else {}
        cgst, sgst, igst = _tax_heads(gst, meta={**inv_meta, **extra}, party_gstin=extra.get("customerGstin") or "", home_code=home_code)
        rows.append({
            "creditNoteNumber": extra["creditNoteNumber"],
            "creditNoteDate": ret.return_date,
            "invoiceNumber": ret.invoice_number,
            "invoiceDate": extra.get("invoiceDate") or "",
            "customerName": ret.customer_name,
            "customerGstin": extra.get("customerGstin") or "",
            "taxableValue": round(float(extra.get("taxableValue") or 0), 2),
            "gstRate": float(extra.get("gstRate") or 0),
            "cgst": cgst,
            "sgst": sgst,
            "igst": igst,
            "totalGst": round(gst, 2),
            "noteValue": round(float(ret.refund_amount or 0), 2),
        })
    return rows


def _debit_notes(month=None):
    """Debit notes for goods sent back to suppliers."""
    from billing.totals import home_state_code
    from operations.models import PurchaseReturn

    home_code = home_state_code()
    rows = []
    for ret in PurchaseReturn.objects.active().order_by("-id"):
        if month and (ret.return_date or "")[:7] != month:
            continue
        gst = float(ret.gst_amount or 0)
        sup_gstin = (ret.extra or {}).get("supplierGstin") or ""
        cgst, sgst, igst = _tax_heads(gst, meta=ret.extra or {}, party_gstin=sup_gstin, home_code=home_code)
        rows.append({
            "debitNoteNumber": ret.debit_note_number, "debitNoteDate": ret.return_date,
            "receiptNumber": ret.receipt_number, "supplierName": ret.supplier_name,
            "supplierGstin": sup_gstin,
            "taxableValue": round(float(ret.taxable_amount or 0), 2),
            "cgst": cgst, "sgst": sgst, "igst": igst, "totalGst": round(gst, 2),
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


def _metal_split_sales(invoices):
    """Sales (before GST) and grams sold, gold vs silver, from each bill's lines.

    A bill's taxable value is shared out by its lines' amounts, so the two
    parts always add up to the bill's taxable value."""
    from billing.totals import item_total
    from core.metals import SILVER, metal_of_purity

    out = {"GOLD": {"taxable": 0.0, "grams": 0.0, "bills": 0}, "SILVER": {"taxable": 0.0, "grams": 0.0, "bills": 0}}
    for inv in invoices:
        lines = [x for x in (inv.items or []) if isinstance(x, dict) and not x.get("returned")]
        taxable = float(inv.taxable_amount) - float(credit_note_taxable(inv))
        amounts = []
        for line in lines:
            metal = metal_of_purity(line.get("goldPurity") or line.get("purity") or "")
            amounts.append((metal, float(item_total(line)), float(line.get("netWeightGrams") or 0)))
        base = sum(a for _, a, _ in amounts)
        seen = set()
        if not amounts or base <= 0:
            out["GOLD"]["taxable"] += taxable
            out["GOLD"]["bills"] += 1
            continue
        for metal, amount, grams in amounts:
            key = "SILVER" if metal == SILVER else "GOLD"
            out[key]["taxable"] += taxable * amount / base
            out[key]["grams"] += grams
            seen.add(key)
        for key in seen:
            out[key]["bills"] += 1
    return {k.lower(): {"taxable": round(v["taxable"], 2), "grams": round(v["grams"], 3), "bills": v["bills"]}
            for k, v in out.items()}


def ca_overview(query=None):
    invoices = _branch_invoices(query)
    purchases = list(PurchaseReceipt.objects.active())
    expenses = list(Expense.objects.active())
    old_gold = list(OldGoldVoucher.objects.active())
    month = str((query or {}).get("month") or "")[:7]
    if month:
        # One month only (the top-bar date picks it).
        invoices = [i for i in invoices if _inv_month(i) == month]
        purchases = [p for p in purchases if (p.receipt_date or "")[:7] == month]
        expenses = [e for e in expenses if str(e.expense_date or "")[:7] == month]
        old_gold = [v for v in old_gold if str(getattr(v, "voucher_date", "") or v.created_at)[:7] == month]

    # Net of sales returns (credit notes).
    total_sales = sum(float(i.total_amount) - float(credit_note_total(i)) for i in invoices)
    total_taxable = sum(float(i.taxable_amount) - float(credit_note_taxable(i)) for i in invoices)
    output_gst = sum(float(i.gst_amount) for i in invoices) - sum(
        float(credit_note_total(i) - credit_note_taxable(i)) for i in invoices)
    total_purchases = sum(float(p.total_amount) - float((p.extra or {}).get("debitNoteTotal") or 0) for p in purchases)
    total_expenses = sum(float(e.amount) for e in expenses if e.category != LOAN_PRINCIPAL_CATEGORY)
    total_old_gold = sum(float(v.total_valuation_amount) for v in old_gold if (v.metal or "GOLD") != "SILVER")
    total_old_silver = sum(float(v.total_valuation_amount) for v in old_gold if v.metal == "SILVER")
    silver_purchases = sum(
        float(p.total_amount) for p in purchases
        if p.items and all(isinstance(x, dict) and _silver_purchase_line(x) for x in p.items))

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
        "totalOldSilverPurchases": round(total_old_silver, 2),
        # Gold vs silver, for the CA: sales before GST and grams, and silver bought.
        "salesByMetal": _metal_split_sales(invoices),
        "silverPurchases": round(silver_purchases, 2),
        **_overview_cards(query, invoices, total_taxable, output_gst, b2b_count),
    }


def _overview_cards(query, invoices, total_taxable, output_gst, b2b_count):
    """The four cards on the CA screen: sales, GST payable after ITC, vault stock, profit."""
    b2b_taxable = sum(float(i.taxable_amount) - float(credit_note_taxable(i)) for i in invoices if (i.customer_gstin or "").strip())
    gst = gstr3b_report(query)
    stock = stock_register_report(query)
    pnl = (build_profit_loss(query=query) or {}).get("summary") or {}
    return {
        "sales": {
            "totalTaxableSales": round(total_taxable, 2),
            "b2bSalesTaxable": round(b2b_taxable, 2),
            "b2cSalesTaxable": round(total_taxable - b2b_taxable, 2),
            "totalOutputGst": round(output_gst, 2),
        },
        "purchasesAndItc": {
            "totalEligibleItc": gst["eligibleItc"]["totalItc"],
            "netGstPayableCash": gst["netTaxPayable"],
        },
        "stock": {
            "fineGoldClosingGrams": stock["goldLedger"]["closingPhysicalGrams"],
            "fineGoldClosingValuation": stock["goldLedger"]["stockValuationInr"],
            "silverClosingGrams": stock["silverLedger"]["closingPhysicalGrams"],
            "silverClosingValuation": stock["silverLedger"]["stockValuationInr"],
            "diamondsClosingCarats": stock["diamondLedger"]["closingPhysicalCarats"],
            "diamondsClosingValuation": stock["diamondLedger"]["stockValuationInr"],
        },
        "financials": {
            "netProfit": round(float(pnl.get("netProfit") or 0), 2),
            "netMarginPercent": pnl.get("netMarginPercent") or 0,
            "operatingExpenses": round(float(pnl.get("operatingExpenses") or 0), 2),
        },
    }


def gstr1_report(query=None):
    from billing.totals import home_state_code

    home_code = home_state_code()
    invoices = sorted(_branch_invoices(query), key=lambda inv: ((inv.invoice_date or ""), inv.pk), reverse=True)
    month_filter = (query or {}).get("month")
    b2b = []
    b2c = []
    for inv in invoices:
        if month_filter and _inv_month(inv) != month_filter:
            continue
        gst = float(inv.gst_amount)
        taxable = float(inv.taxable_amount)
        cgst, sgst, igst = _tax_heads(gst, meta=inv.metadata or {}, party_gstin=inv.customer_gstin or "", home_code=home_code)
        row = {
            "id": str(inv.pk),
            "invoiceNumber": inv.invoice_number,
            "invoiceDate": inv.invoice_date,
            "customerName": inv.customer_name,
            "customerGstin": inv.customer_gstin,
            "taxableValue": round(taxable, 2),
            "gstRate": float(inv.gst_rate),
            "cgst": cgst,
            "sgst": sgst,
            "igst": igst,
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
            "totalCgst": round(sum(r["cgst"] for r in b2b + b2c), 2),
            "totalSgst": round(sum(r["sgst"] for r in b2b + b2c), 2),
            "totalIgst": round(sum(r["igst"] for r in b2b + b2c), 2),
            "totalGst": round(sum(r["totalGst"] for r in b2b + b2c), 2),
            "totalInvoiceValue": round(sum(r["invoiceValue"] for r in b2b + b2c), 2),
        },
    }


def gstr3b_report(query=None):
    from billing.totals import home_state_code

    home_code = home_state_code()
    invoices = _branch_invoices(query)
    purchases = list(PurchaseReceipt.objects.select_related("supplier").active())
    month_filter = (query or {}).get("month")

    if month_filter:
        invoices = [i for i in invoices if _inv_month(i) == month_filter]
        purchases = [p for p in purchases if (p.receipt_date or "")[:7] == month_filter]

    # Sales returns (credit notes) reduce the tax on outward supplies.
    credit_notes = _credit_notes(month_filter)
    out_taxable = sum(float(i.taxable_amount) for i in invoices) - sum(r["taxableValue"] for r in credit_notes)
    out_cgst = out_sgst = out_igst = 0.0
    for inv in invoices:
        cg, sg, ig = _tax_heads(float(inv.gst_amount or 0), meta=inv.metadata or {}, party_gstin=inv.customer_gstin or "", home_code=home_code)
        out_cgst += cg
        out_sgst += sg
        out_igst += ig
    for cn in credit_notes:
        out_cgst -= cn["cgst"]
        out_sgst -= cn["sgst"]
        out_igst -= cn["igst"]
    out_cgst = round(max(0.0, out_cgst), 2)
    out_sgst = round(max(0.0, out_sgst), 2)
    out_igst = round(max(0.0, out_igst), 2)
    out_gst = round(out_cgst + out_sgst + out_igst, 2)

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
    in_cgst = in_sgst = in_igst = 0.0
    for pur in purchases:
        pgst = _purchase_gst(pur)
        pmeta = pur.extra or {}
        sup_gstin = pmeta.get("supplierGstin") or (pur.supplier.gstin if pur.supplier_id and pur.supplier else "")
        cg, sg, ig = _tax_heads(pgst, meta=pmeta, party_gstin=sup_gstin, home_code=home_code)
        in_cgst += cg
        in_sgst += sg
        in_igst += ig
    for dn in debit_notes:
        in_cgst -= dn["cgst"]
        in_sgst -= dn["sgst"]
        in_igst -= dn["igst"]
    in_cgst = round(max(0.0, in_cgst), 2)
    in_sgst = round(max(0.0, in_sgst), 2)
    in_igst = round(max(0.0, in_igst), 2)
    in_itc = round(in_cgst + in_sgst + in_igst, 2)

    net_payable = max(0.0, round(out_gst - in_itc, 2))
    return {
        "outwardSupplies": {
            "taxableValue": round(out_taxable, 2),
            "cgst": out_cgst,
            "sgst": out_sgst,
            "igst": out_igst,
            "totalTax": out_gst,
        },
        "eligibleItc": {
            "purchaseValue": round(in_taxable, 2),
            "cgst": in_cgst,
            "sgst": in_sgst,
            "igst": in_igst,
            "totalItc": in_itc,
        },
        "netTaxPayable": net_payable,
        "debitNotes": debit_notes,
    }


def _silver_purchase_line(line):
    from operations.services import _is_silver_line

    item = line.get("item") if isinstance(line.get("item"), dict) else line
    return _is_silver_line({**item, "category": line.get("category") or item.get("category")})


def stock_register_report(query=None):
    from core.metals import SILVER, metal_of_purity

    jewellery = list(JewelleryStock.objects.active())
    bullion = list(BullionStock.objects.active())
    diamonds = list(DiamondLot.objects.active())
    silver_bars = [b for b in bullion if b.metal == SILVER]
    silver_pieces = [j for j in jewellery if metal_of_purity(j.gold_purity) == SILVER]

    return {
        # Silver on its own (bars and silver jewellery); the totals below include it.
        "silver": {
            "bullionCount": len(silver_bars),
            "bullionWeight": round(sum(float(b.weight_grams) for b in silver_bars), 3),
            "bullionValue": round(sum(float(b.total_purchase_cost) for b in silver_bars), 2),
            "jewelleryCount": len(silver_pieces),
            "jewelleryNetWeight": round(sum(float(j.net_weight_grams) for j in silver_pieces), 3),
            "jewelleryCostValue": round(sum(float(j.cost_price) for j in silver_pieces), 2),
        },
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
        **_metal_ledgers(bullion, jewellery, diamonds),
    }


def _metal_ledgers(bullion, jewellery, diamonds):
    """Gold, silver and diamond movement for the CA stock register (all time, in grams/carats).

    Closing = bars in the vault (fine weight) + jewellery still in stock (net weight).
    Gold and silver are kept apart; each is valued at today's rate (24K / silver 999)."""
    from billing.models import TaxInvoice
    from core.metals import SILVER, metal_of_purity
    from core.services.rates import get_rates_dict
    from karigar.services.parties import material_balances

    rates = get_rates_dict()
    in_stock = ("IN_STOCK", "ON_DISPLAY", "RESERVED", "ON_APPROVAL", "AT_HALLMARKING")
    sold_grams = {"GOLD": 0.0, "SILVER": 0.0}
    sold_carats = 0.0
    for inv in TaxInvoice.objects.active():
        for line in inv.items or []:
            if not isinstance(line, dict) or line.get("returned"):
                continue
            key = "SILVER" if metal_of_purity(line.get("goldPurity") or line.get("purity") or "") == SILVER else "GOLD"
            sold_grams[key] += float(line.get("netWeightGrams") or 0)
            sold_carats += float(line.get("diamondCarats") or 0)
    karigars = material_balances().get("karigars") or []

    def ledger(metal, rate):
        bars = [b for b in bullion if (b.metal or "GOLD") == metal and b.status not in ("REFINED", "EXHAUSTED", "SOLD")]
        pieces = [j for j in jewellery if (metal_of_purity(j.gold_purity) == SILVER) == (metal == SILVER)
                  and str(j.status or "").upper() in in_stock]
        opening = sum(float(b.weight_grams) for b in bars if b.entry_type == "OPENING_STOCK")
        bought = sum(float(b.weight_grams) for b in bars if b.entry_type != "OPENING_STOCK")
        bar_fine = sum(float(b.weight_grams) * float(b.purity_percentage or 99.9) / 100 for b in bars)
        piece_net = sum(float(j.net_weight_grams) for j in pieces)
        part = "silver" if metal == SILVER else "gold"
        held = sum(float((k.get(part) or {}).get("heldGrams") or 0) for k in karigars)
        loss = sum(float((k.get(part) or {}).get("recordedLossGrams") or 0) for k in karigars)
        closing = round(bar_fine + piece_net, 3)
        return {
            "openingGrams": round(opening, 3),
            "purchasesBullionGrams": round(bought, 3),
            "salesDispatchedGrams": round(sold_grams[metal], 3),
            "karigarNetIssuedGrams": round(held, 3),
            "manufacturingGhatLossGrams": round(loss, 3),
            "closingPhysicalGrams": closing,
            "goldRatePerGram24k": rate,
            "ratePerGram": rate,
            "stockValuationInr": round(bar_fine * rate + sum(float(j.cost_price) for j in pieces), 2),
        }

    gold_rate = float(rates.get("gold24k") or 0)
    silver_rate = float(rates.get("silver") or 0)
    lots_value = sum(float(d.available_carats) * float(d.rate_per_carat) for d in diamonds)
    lots_carats = sum(float(d.available_carats) for d in diamonds)
    return {
        "goldLedger": ledger("GOLD", gold_rate),
        "silverLedger": ledger("SILVER", silver_rate),
        "diamondLedger": {
            "openingCarats": 0,
            "inwardPurchasesCarats": round(sum(float(d.total_carats) for d in diamonds), 3),
            "studdedInvoicedCarats": round(sold_carats, 3),
            "closingPhysicalCarats": round(lots_carats, 3),
            "averageValuationPerCarat": round(lots_value / lots_carats, 2) if lots_carats else 0,
            "stockValuationInr": round(lots_value, 2),
        },
        "auditorNotes": (
            "Closing stock = bars in the vault (fine weight) plus jewellery still in stock (net weight). "
            "Gold is valued at today's 24K rate and silver at today's 999 rate; jewellery at cost. "
            "Metal with karigars is shown separately and is not in closing stock."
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
    from accounting.services.rozmel import build_rozmel_summary
    from crm.models import CustomerProfile, CustomerRateBooking, SchemeEnrollment

    stock = stock_register_report(query)
    inventory_assets = round(stock["jewelleryCostValue"] + stock["bullionValue"] + stock["diamondValue"], 2)

    invoices = list(TaxInvoice.objects.active())
    receivables = round(sum(float(amount_due(i)) for i in invoices), 2)

    closing_balances = (build_rozmel_summary(all_dates=True).get("balances") or {}).get("closing") or {}
    cash_balance = max(0.0, round(float(closing_balances.get("cash") or 0), 2))
    bank_balance = round(float(closing_balances.get("bank") or 0), 2)

    purchases = list(PurchaseReceipt.objects.active())
    payables = round(sum(_purchase_due(p) for p in purchases), 2)
    loans = round(sum(float(l.outstanding_principal) for l in BusinessLoan.objects.active()), 2)
    scheme_liability = round(sum(float(s.total_paid_amount) for s in SchemeEnrollment.objects.active().exclude(status="REDEEMED")), 2)
    rate_booking_liability = round(sum(float(b.advance_amount) for b in CustomerRateBooking.objects.active().filter(status="ACTIVE")), 2)
    wallet_liability = round(sum(float(c.wallet_balance) for c in CustomerProfile.objects.active()), 2)

    total_assets = round(inventory_assets + receivables + cash_balance + max(0.0, bank_balance), 2)
    total_liabilities = round(payables + loans + scheme_liability + rate_booking_liability + wallet_liability, 2)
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
            "rateBookingLiability": rate_booking_liability,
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
