from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from core.base import make_code
from inventory.models import DiamondLot, JewelleryStock
from karigar.models import PartyAccount, PartyLedgerEntry
from karigar.serializers import PartyAccountSerializer, PartyLedgerEntrySerializer


def n(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


# Deposits earmarked for schemes / rate locks sit in Cashbook & Liability accounts
# until redeemed onto an invoice; they must not clear open order/invoice khata dues early.
EARMARKED_DEPOSIT_CATEGORIES = {"SCHEME_INSTALLMENT", "RATE_BOOKING_ADVANCE", "RATE_BOOKING_REFUND"}


def _party_ledger_qs(party):
    q = Q(party=party) | Q(party_name__iexact=(party.name or "").strip())
    if (party.firm_name or "").strip():
        q |= Q(party_name__iexact=party.firm_name.strip())
    return PartyLedgerEntry.objects.active().filter(q).exclude(category__in=EARMARKED_DEPOSIT_CATEGORIES)


def balance_for_party(party, up_to=None):
    """Party balance; with up_to ('YYYY-MM-DD') only entries up to that day count."""
    qs = _party_ledger_qs(party)
    if up_to:
        qs = qs.filter(entry_date__lte=str(up_to)[:10])
    entries = list(qs.values(
        "transaction_type", "gold_weight_grams", "diamond_carats", "diamond_pieces", "amount", "category", "metal"
    ))
    is_customer = str(getattr(party, "party_type", "") or "").upper() == "CUSTOMER"
    # Dealers: the gold / stones on their purchase bills are what we bought
    # from them, so those count up (shown as "Bought" on the card).
    is_dealer = str(getattr(party, "party_type", "") or "").upper() in ("DIAMOND_SUPPLIER", "BULLION_SUPPLIER")

    def net(field, debit_positive=True, metal=None):
        rows = entries if metal is None else [r for r in entries if (r.get("metal") or "GOLD") == metal]
        if debit_positive:
            return sum(float(row[field] or 0) * (-1 if row["transaction_type"] == "CREDIT" else 1) for row in rows)
        return sum(float(row[field] or 0) * (1 if row["transaction_type"] == "CREDIT" else -1) for row in rows)

    # Value of everything bought from a dealer (purchase bills incl. GST).
    # Value of everything bought from a dealer, less goods sent back (debit notes).
    bought_value = sum(float(row["amount"] or 0) for row in entries
                       if row["category"] == "PURCHASE_BILL" and row["transaction_type"] == "CREDIT") if is_dealer else 0.0
    if is_dealer:
        bought_value -= sum(float(row["amount"] or 0) for row in entries if row["category"] == "PURCHASE_RETURN")
    return {
        "boughtValue": round(bought_value, 2),
        # Gold and silver are separate balances (each ledger row says its metal).
        "gold": round(net("gold_weight_grams", debit_positive=not (is_customer or is_dealer), metal="GOLD"), 3),
        "silver": round(net("gold_weight_grams", debit_positive=not (is_customer or is_dealer), metal="SILVER"), 3),
        "diaCts": round(net("diamond_carats", debit_positive=not (is_customer or is_dealer)), 3),
        "diaPcs": int(net("diamond_pieces", debit_positive=not (is_customer or is_dealer))),
        "cash": round(net("amount", debit_positive=not is_customer), 2),
    }


def _customer_orders_and_invoices(party):
    from billing.models import TaxInvoice
    from orders.models import ManufacturingOrder

    name_q = Q(customer_name__iexact=(party.name or "").strip())
    if (party.firm_name or "").strip():
        name_q |= Q(customer_name__iexact=party.firm_name.strip())
    if (party.phone or "").strip():
        name_q |= Q(customer_phone=(party.phone or "").strip())

    orders_qs = list(ManufacturingOrder.objects.active().filter(name_q))
    invoices_qs = list(TaxInvoice.objects.active().filter(name_q))
    return orders_qs, invoices_qs


# Money given back to a customer on a bill (refunds, payment corrections).
MONEY_BACK_CATEGORIES = {"INVOICE_PAYMENT_REVERSAL", "INVOICE_REFUND", "SALES_RETURN_REFUND", "BILL_CANCEL_REFUND"}


def _customer_summary(party, ledgers=None, orders_qs=None, invoices_qs=None, up_to=None):
    if orders_qs is None or invoices_qs is None:
        orders_qs, invoices_qs = _customer_orders_and_invoices(party)
    if ledgers is None:
        ledgers = list(_party_ledger_qs(party))
    if up_to:
        cutoff = str(up_to)[:10]
        orders_qs = [
            o for o in orders_qs
            if str(o.order_date or (o.created_at.date().isoformat() if getattr(o, "created_at", None) else "") or "")[:10] <= cutoff
        ]
        invoices_qs = [
            inv for inv in invoices_qs
            if str(inv.invoice_date or (inv.created_at.date().isoformat() if getattr(inv, "created_at", None) else "") or "")[:10] <= cutoff
        ]
        ledgers = [
            e for e in ledgers
            if str(getattr(e, "entry_date", "") or "")[:10] <= cutoff
        ]

    invoice_order_nos = {
        (inv.order_number or "").strip().upper()
        for inv in invoices_qs
        if (inv.order_number or "").strip()
    }
    uninvoiced_orders = [
        o for o in orders_qs
        if (o.order_number or "").strip().upper() not in invoice_order_nos
    ]

    delivered_statuses = {"DELIVERED", "COMPLETED_INVOICED", "SHIPPED"}
    delivered_count = sum(1 for o in orders_qs if str(o.status or "").upper() in delivered_statuses)

    # Bills count net of sales returns; money paid back is no longer "paid".
    total_order_value = round(
        sum(float(inv.total_amount or 0)
            - float((getattr(inv, "metadata", None) or {}).get("creditNoteTotal") or 0) for inv in invoices_qs)
        + sum(float(o.total_amount or 0) for o in uninvoiced_orders),
        2,
    )
    paid_from_docs = round(
        sum(float(inv.paid_amount or 0) - float(getattr(inv, "refunded_amount", 0) or 0) for inv in invoices_qs)
        + sum(float(o.paid_amount or 0) for o in uninvoiced_orders),
        2,
    )
    credit_ledger_cash = round(
        sum(float(e.amount or 0) for e in ledgers if str(e.transaction_type or "").upper() == "CREDIT")
        - sum(float(e.amount or 0) for e in ledgers if (getattr(e, "category", "") or "") in MONEY_BACK_CATEGORIES),
        2,
    )
    standalone_advances = round(
        sum(
            float(e.amount or 0)
            for e in ledgers
            if str(e.transaction_type or "").upper() == "CREDIT"
            and (getattr(e, "category", "") or "") == "CUSTOMER_ADVANCE"
        ),
        2,
    )
    total_advance_paid = round(max(paid_from_docs + standalone_advances, credit_ledger_cash), 2)
    total_balance_due = round(max(0.0, total_order_value - total_advance_paid), 2)
    refunded_cash = round(
        sum(
            float(e.amount or 0)
            for e in ledgers
            if str(e.transaction_type or "").upper() == "DEBIT"
            and (getattr(e, "category", "") or "") in ("CASH_PAID", "CUSTOMER_REFUND")
        ),
        2,
    )
    customer_advance_balance = round(max(0.0, total_advance_paid - total_order_value - refunded_cash), 2)

    return {
        "totalOrdersCount": len(orders_qs),
        "deliveredOrdersCount": delivered_count,
        "totalInvoicesCount": len(invoices_qs),
        "totalOrderValue": total_order_value,
        "totalAdvancePaid": total_advance_paid,
        "totalBalanceDue": total_balance_due,
        "customerAdvanceBalance": customer_advance_balance,
    }


def _customer_refundable_credit(party, summary=None):
    """Excess customer advance/credit available for cash refund."""
    summary = summary if summary is not None else _customer_summary(party)
    refunded = sum(
        float(e.amount or 0)
        for e in _party_ledger_qs(party)
        if str(e.transaction_type or "").upper() == "DEBIT" and (e.category or "") in ("CASH_PAID", "CUSTOMER_REFUND")
    )
    return round(
        max(0.0, float(summary.get("totalAdvancePaid") or 0) - float(summary.get("totalOrderValue") or 0) - refunded),
        2,
    )


def bal_fields(party, up_to=None):
    """Balances for the party list; up_to = a past day from the top-bar date."""
    current = balance_for_party(party, up_to=up_to)
    base = {
        "currentGoldBalanceGrams": current["gold"],
        "currentSilverBalanceGrams": current.get("silver", 0.0),
        "currentDiamondBalanceCts": current["diaCts"],
        "currentDiamondBalancePcs": current["diaPcs"],
        "currentLedgerBalanceCash": current["cash"],
        "totalPurchasedValue": current.get("boughtValue", 0.0),
    }
    if str(party.party_type or "").upper() == "CUSTOMER":
        base.update(_customer_summary(party, up_to=up_to) if up_to else _customer_summary(party))
    return base


def balance_from_id(pk):
    party = PartyAccount.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
    if not party:
        return {"gold": 0, "silver": 0, "diaCts": 0, "diaPcs": 0, "cash": 0}
    return balance_for_party(party)


def party_statement(party_id, up_to=None):
    """Passbook; up_to ('YYYY-MM-DD') shows it as it stood at the end of that day."""
    if not str(party_id).isdigit():
        return None
    party = PartyAccount.objects.active().filter(pk=int(party_id)).first()
    if not party:
        return None

    from billing.serializers import TaxInvoiceSerializer
    from orders.utils import order_payload

    ledger_qs = _party_ledger_qs(party)
    if up_to:
        ledger_qs = ledger_qs.filter(entry_date__lte=str(up_to)[:10])
    ledgers = list(ledger_qs.order_by("entry_date", "id"))
    orders_qs, invoices_qs = _customer_orders_and_invoices(party)
    tx_rows = PartyLedgerEntrySerializer(ledgers, many=True).data

    # Include unposted customer Sales Invoices as Debit rows so T-Ledger Debit vs Credit balances accurately
    if str(party.party_type or "").upper() == "CUSTOMER":
        # A refund row names its bill too; it must not hide the bill's sale row.
        # Non-cash gold debits (e.g. CUSTOMER_GOLD_DUE) mention the order/bill too,
        # and must never suppress the invoice's rupee sale row.
        sale_debits = [row for row in tx_rows
                       if row.get("transactionType") == "DEBIT"
                       and row.get("category") not in (MONEY_BACK_CATEGORIES | {"CUSTOMER_GOLD_DUE", "GOLD_ISSUE"})]
        existing_debit_refs = {str(row.get("voucherNo") or "").strip().upper() for row in sale_debits}
        existing_debit_descs = " ".join(str(row.get("description") or "").upper() for row in sale_debits)
        # Merge order-linked CUSTOMER_GOLD_DUE rows onto their invoice's FINISHED_GOODS_SALE
        # DEBIT row so an order's gold due and cash amount appear on one ledger line.
        gold_due_by_order_id = {}
        gold_due_by_order_no = {}
        gold_due_by_inv_no = {}
        for row in tx_rows:
            if row.get("transactionType") == "DEBIT" and row.get("category") == "CUSTOMER_GOLD_DUE":
                oid = str(row.get("orderId") or "").strip()
                ono = str(row.get("orderNumber") or "").strip().upper()
                ino = str(row.get("invoiceNumber") or "").strip().upper()
                if oid:
                    gold_due_by_order_id.setdefault(oid, []).append(row)
                if ono:
                    gold_due_by_order_no.setdefault(ono, []).append(row)
                if ino:
                    gold_due_by_inv_no.setdefault(ino, []).append(row)

        merged_gold_ids = set()
        for inv in invoices_qs:
            inv_no = str(inv.invoice_number or "").strip()
            if inv_no and inv_no.upper() not in existing_debit_refs and inv_no.upper() not in existing_debit_descs:
                matched_gold = []
                if inv.order_id and str(inv.order_id) in gold_due_by_order_id:
                    matched_gold = gold_due_by_order_id[str(inv.order_id)]
                elif (inv.order_number or "").strip().upper() in gold_due_by_order_no:
                    matched_gold = gold_due_by_order_no[(inv.order_number or "").strip().upper()]
                elif inv_no.upper() in gold_due_by_inv_no:
                    matched_gold = gold_due_by_inv_no[inv_no.upper()]

                combined_gold = round(sum(float(g.get("goldWeightGrams") or 0) for g in matched_gold), 3)
                gold_vouchers = [str(g.get("voucherNo") or "") for g in matched_gold if g.get("voucherNo")]
                for g in matched_gold:
                    if g.get("id") is not None:
                        merged_gold_ids.add(str(g["id"]))

                tx_rows.append({
                    "id": f"inv-{inv.pk}",
                    "voucherNo": inv_no,
                    "invoiceNumber": inv_no,
                    "orderNumber": inv.order_number or "",
                    "date": inv.invoice_date or "",
                    "partyId": str(party.pk),
                    "partyName": party.name,
                    "partyType": "CUSTOMER",
                    "category": "FINISHED_GOODS_SALE",
                    "transactionType": "DEBIT",
                    "amount": float(inv.total_amount or 0),
                    "goldWeightGrams": combined_gold,
                    "goldPurity": "24K" if combined_gold > 0 else "",
                    "goldVoucherNo": ", ".join(gold_vouchers),
                    "diamondCarats": 0,
                    "paymentMode": (inv.metadata or {}).get("paymentMode") or "Tax Invoice",
                    "description": (
                        f"Sales Invoice {inv_no} + Pure Gold Due ({combined_gold:.3f}g 24K)"
                        if combined_gold > 0 else f"Sales Invoice {inv_no}"
                    ),
                    "isInvoiceDebit": True,
                })
            # Each sales return is a credit note in the customer's favour.
            for ret in inv.returns or []:
                if isinstance(ret, dict) and float(ret.get("creditAmount") or 0) > 0:
                    tx_rows.append({
                        "id": f"cn-{ret.get('creditNoteNumber')}",
                        "voucherNo": ret.get("creditNoteNumber") or "",
                        "invoiceNumber": inv_no,
                        "date": ret.get("date") or "",
                        "partyId": str(party.pk),
                        "partyName": party.name,
                        "partyType": "CUSTOMER",
                        "category": "SALES_RETURN_CREDIT_NOTE",
                        "transactionType": "CREDIT",
                        "amount": float(ret.get("creditAmount") or 0),
                        "goldWeightGrams": 0,
                        "diamondCarats": 0,
                        "paymentMode": "Credit Note",
                        "description": f"Sales return {ret.get('creditNoteNumber')} on bill {inv_no}: {ret.get('description') or ''}",
                    })
        if merged_gold_ids:
            tx_rows = [r for r in tx_rows if str(r.get("id") or "") not in merged_gold_ids]

    if up_to:
        # Bill / credit-note rows added above also stop at that day.
        tx_rows = [r for r in tx_rows if not str(r.get("date") or r.get("entryDate") or "")[:10]
                   or str(r.get("date") or r.get("entryDate") or "")[:10] <= str(up_to)[:10]]
    balances = balance_for_party(party, up_to=up_to)
    summary = {**balances}
    if str(party.party_type or "").upper() == "CUSTOMER":
        summary.update(_customer_summary(party, ledgers=ledgers, orders_qs=orders_qs, invoices_qs=invoices_qs))

    return {
        "party": PartyAccountSerializer(party).data,
        "summary": summary,
        "balances": balances,
        "transactions": tx_rows,
        "orders": [order_payload(o) for o in orders_qs],
        "invoices": TaxInvoiceSerializer(invoices_qs, many=True).data,
    }


@transaction.atomic
def record_party_action(party_id, payload, action):
    """Post a karigar/party transaction and move the matching stock.

    Errors are returned as (None, message); stock written before the error
    is rolled back so the vault and the ledger never disagree.
    """
    from inventory.services import InsufficientStock, StockRuleError

    try:
        result, error = _record_party_action(party_id, payload, action)
    except (InsufficientStock, StockRuleError) as exc:
        result, error = None, str(exc)
    if error:
        transaction.set_rollback(True)
    return result, error


def _record_party_action(party_id, payload, action):
    action = {"issue-metal": "issue-gold", "return-metal": "receive-gold"}.get(action, action)
    party = PartyAccount.objects.active().filter(pk=int(party_id)).first() if str(party_id).isdigit() else None
    if not party:
        return None, "Party not found."

    amount = n(payload.get("amount"))
    gross = n(payload.get("grossWeightGrams", payload.get("goldWeightGrams")))
    diamond_carats = n(payload.get("diamondCarats", payload.get("carats")))
    diamond_pieces = int(n(payload.get("diamondPieces", payload.get("pieces"))))

    entry_kwargs = {
        "voucher_no": payload.get("voucherNo") or make_code("VOUCH"),
        "entry_date": payload.get("date") or date.today().isoformat(),
        "party": party,
        "party_name": party.name,
        "party_type": party.party_type or "MANUFACTURER_KARIGAR",
        "notes": payload.get("notes", ""),
    }

    # Gold or silver: as chosen on the form, else from the purity (925 -> silver).
    from core.metals import metal_of_purity, norm_metal

    metal = norm_metal(payload.get("metal"), default=metal_of_purity(payload.get("goldPurity") or "18K"))
    metal_word = "silver" if metal == "SILVER" else "gold"

    if action == "issue-gold":
        from inventory.services import InsufficientStock, issue_bullion
        if gross <= 0:
            return None, f"Enter the {metal_word} weight to issue."
        try:
            issue_bullion(
                gross, reference_number=str(payload.get("jobCardNumber") or ""),
                note=f"Issued to {party.name}", movement_type="KARIGAR_ISSUE", metal=metal,
            )
        except InsufficientStock as exc:
            return None, str(exc)
        entry_kwargs.update({
            "category": "GOLD_ISSUE",
            "transaction_type": "DEBIT",
            "gold_weight_grams": Decimal(str(gross)),
            "net_weight_grams": Decimal(str(n(payload.get("netWeightGrams")) or gross)),
            "gold_purity": payload.get("goldPurity", "18K"),
            "metal": metal,
            "job_card_number": payload.get("jobCardNumber", ""),
            "design_number": payload.get("designNumber", ""),
            "description": f"Issued {gross:.3f}g {metal_word} to {party.name}",
        })
    elif action == "receive-gold":
        from inventory.services import receive_bullion, resolve_purity_percentage

        def purity_for_karat(label):  # also knows silver purities from the masters
            return resolve_purity_percentage(label)
        weight = n(payload.get("finishedWeightGrams", payload.get("grossWeightGrams")))
        scrap = n(payload.get("scrapWeightGrams"))
        unused = n(payload.get("unusedWeightGrams"))
        loss = n(payload.get("goldLossGrams"))
        issued = n(payload.get("issuedWeightGrams"))
        if weight < 0 or scrap < 0 or loss < 0 or unused < 0:
            return None, "Weights cannot be negative."
        if issued > 0 and weight + scrap + unused + loss > issued * 1.1:
            return None, "Received, scrap, unused and loss weight exceed the issued weight."
        job_card = str(payload.get("jobCardNumber") or "")
        source = f"{party.name}{f' ({job_card})' if job_card else ''}"
        # Scrap goes to its own batch pending refining; clean unused gold
        # goes straight back into usable stock.
        scrap_batch = receive_bullion(scrap, scrap=True, source=source, reference_number=job_card,
                                      purity_percentage=payload.get("purityPercentage"),
                                      fallback_purity=purity_for_karat(payload.get("goldPurity")),
                                      note=f"Scrap from {party.name}", metal=metal)
        unused_batch = receive_bullion(unused, scrap=False, source=source, reference_number=job_card,
                                       purity_percentage=payload.get("purityPercentage"),
                                       fallback_purity=purity_for_karat(payload.get("goldPurity")),
                                       note=f"Unused {metal_word} returned by {party.name}", metal=metal)
        # Loss on this job against the wastage agreed with the karigar.
        job_base = weight + scrap + unused + loss
        loss_pct = round(loss / job_base * 100, 2) if job_base else 0.0
        allowed_pct = agreed_wastage_pct(party)
        excess = round(max(0.0, loss - job_base * allowed_pct / 100), 3)
        entry_kwargs["extra"] = {
            "unusedGoldGrams": unused,
            "scrapBatch": scrap_batch.batch_number if scrap_batch else "",
            "unusedGoldBatch": unused_batch.batch_number if unused_batch else "",
            "lossPercent": loss_pct,
            "wastageAllowedPercent": allowed_pct,
            "excessLossGrams": excess,
        }
        entry_kwargs.update({
            "category": "GOLD_RETURN",
            "transaction_type": "CREDIT",
            "metal": metal,
            "gold_weight_grams": Decimal(str(round(weight + scrap + unused, 3))),
            "finished_weight_grams": Decimal(str(weight)),
            "scrap_weight_grams": Decimal(str(scrap)),
            "gold_loss_grams": Decimal(str(loss)),
            "diamond_carats": Decimal(str(diamond_carats)),
            "diamond_pieces": diamond_pieces,
            "job_card_number": payload.get("jobCardNumber", ""),
            "description": f"Received finished {metal_word} from {party.name}" + (
                f" - loss {loss_pct}% is over the agreed {allowed_pct}% by {excess:.3f}g" if excess > 0 else ""),
        })
        if payload.get("autoAddToStock") and weight > 0:
            from inventory.services import material_sources
            materials = material_sources(job_card, diamonds_set_carats=diamond_carats) if job_card else None
            JewelleryStock.objects.create(
                sku=payload.get("sku") or make_code("JWL"),
                title=payload.get("productTitle") or "Finished jewellery",
                category=payload.get("category") or "Rings",
                gold_purity=payload.get("goldPurity") or "18K",
                gross_weight_grams=Decimal(str(n(payload.get("grossWeightGrams")) or weight)),
                net_weight_grams=Decimal(str(weight)),
                diamond_carats=Decimal(str(diamond_carats)),
                diamond_pieces=diamond_pieces,
                selling_price=Decimal(str(n(payload.get("sellingPrice")))),
                cost_price=Decimal(str(n(payload.get("costPrice")) or (materials or {}).get("materialCost", 0))),
                status="IN_STOCK",
                extra={"materialSources": materials, "jobCardNumber": job_card} if materials else {},
            )
    elif action == "issue-diamonds":
        from inventory.services import issue_diamonds
        # The desk sends several rows (one per lot/shape); older callers send one.
        rows = [r for r in (payload.get("items") or []) if isinstance(r, dict)] or [{
            "lotId": payload.get("lotId") or payload.get("diamondLotId"),
            "carats": diamond_carats, "pieces": diamond_pieces,
        }]
        job_card = str(payload.get("jobCardNumber") or "")
        entries = []
        for row in rows:
            cts, pcs = n(row.get("carats")), int(n(row.get("pieces")))
            if cts <= 0:
                return None, "Enter the carats to issue for every row."
            lot = issue_diamonds(row.get("lotId") or row.get("lotNumber"), cts, pcs, reference_number=job_card,
                                 note=f"Issued to {party.name}", movement_type="KARIGAR_ISSUE")
            entries.append(PartyLedgerEntry.objects.create(**{
                **entry_kwargs,
                "voucher_no": entry_kwargs["voucher_no"] if len(rows) == 1 else f"{entry_kwargs['voucher_no']}-{len(entries) + 1}",
                "category": "DIAMOND_ISSUE",
                "transaction_type": "DEBIT",
                "diamond_carats": Decimal(str(cts)),
                "diamond_pieces": pcs,
                "lot_id": str(lot.pk),
                "job_card_number": job_card,
                "design_number": payload.get("designNumber", ""),
                "description": f"Issued {cts:.3f} ct {row.get('shape') or lot.shape} [{lot.lot_number}] to {party.name}",
                "extra": {"lotNumber": lot.lot_number, "shape": row.get("shape") or lot.shape,
                          "sieveSize": row.get("sieveSize") or lot.sieve_size},
            }))
        return PartyLedgerEntrySerializer(entries[-1]).data, None
    elif action == "receive-diamonds":
        from inventory.services import return_diamonds, returned_diamond_lot
        if diamond_carats <= 0:
            return None, "Enter the carats returned."
        job_card = str(payload.get("jobCardNumber") or "")
        lot_ref = payload.get("lotId") or payload.get("diamondLotId")
        if lot_ref:
            lot = return_diamonds(lot_ref, diamond_carats, diamond_pieces, reference_number=job_card,
                                  note=f"Returned by {party.name}")
        else:
            # Lot not known: keep the stones as their own lot rather than
            # guessing which packet they belong to.
            lot = returned_diamond_lot(diamond_carats, diamond_pieces, source=party.name, reference_number=job_card,
                                       classification=payload.get("diamondType") or "",
                                       shape=payload.get("diamondShape") or "", sieve_size=payload.get("sieveSize") or "")
        broken_cts = n(payload.get("brokenDiamondCarats"))
        entry_kwargs["extra"] = {"brokenDiamondCarats": broken_cts,
                                 "brokenPieces": int(n(payload.get("brokenPieces"))), "lotNumber": lot.lot_number}
        entry_kwargs.update({
            "category": "DIAMOND_RETURN",
            "transaction_type": "CREDIT",
            "diamond_carats": Decimal(str(diamond_carats)),
            "diamond_pieces": diamond_pieces,
            "lot_id": str(lot.pk),
            "job_card_number": payload.get("jobCardNumber", ""),
            "description": f"Received {diamond_carats:.3f} ct diamonds [{lot.lot_number}] from {party.name}",
        })
    elif action in ("pay-cash", "bhav-cut"):
        from orders.utils import _resolve_partner_name
        if amount <= 0:
            return None, "Amount must be greater than zero."
        if action == "pay-cash" and str(party.party_type or "").upper() == "CUSTOMER":
            summary = _customer_summary(party)
            refundable = _customer_refundable_credit(party, summary)
            if refundable <= 0:
                return None, f"{party.name}'s account is fully settled with no refundable credit balance."
            if amount > refundable + 0.01:
                return None, f"Payout ₹{amount:,.2f} exceeds {party.name}'s refundable credit balance (₹{refundable:,.2f})."
        pay_mode = str(payload.get("paymentMode") or "Cash")
        partner_id, partner_name = _resolve_partner_name(payload.get("partnerId") or payload.get("paidByPartner"))
        bank_acc = "" if "cash" in pay_mode.lower() else str(payload.get("bankAccount") or "").strip()
        pay_extra = dict(entry_kwargs.get("extra") or {})
        if partner_id:
            pay_extra["paidByPartner"] = partner_id
            pay_extra["paidByName"] = partner_name
        if bank_acc:
            pay_extra["bankAccount"] = bank_acc
        desc = f"{'Bhav cut' if action == 'bhav-cut' else 'Paid'} ₹{amount:,.2f} to {party.name}"
        if partner_name:
            desc += f" (Paid by {partner_name})"
        entry_kwargs.update({
            "category": "BHAV_CUT" if action == "bhav-cut" else "CASH_PAID",
            "transaction_type": "DEBIT",
            "amount": Decimal(str(amount)),
            "payment_mode": pay_mode,
            "description": desc[:300],
            **({"extra": pay_extra} if pay_extra else {}),
        })
        if action == "bhav-cut":
            rate = n(payload.get("goldRatePerGram", payload.get("ratePerGram")))
            entry_kwargs.update({
                "metal": metal,
                "gold_weight_grams": Decimal(str(round(amount / rate, 3) if rate > 0 else 0)),
                "bhav_rate_per_gram": Decimal(str(rate)),
            })
    elif action == "receive-cash":
        from orders.utils import _resolve_partner_name
        if amount <= 0:
            return None, "Amount must be greater than zero."
        pay_mode = str(payload.get("paymentMode") or "Cash")
        partner_id, partner_name = _resolve_partner_name(payload.get("partnerId") or payload.get("receivedByPartner"))
        bank_acc = "" if "cash" in pay_mode.lower() else str(payload.get("bankAccount") or "").strip()
        rec_extra = dict(entry_kwargs.get("extra") or {})
        if partner_id:
            rec_extra["receivedByPartner"] = partner_id
            rec_extra["receivedByName"] = partner_name
        if bank_acc:
            rec_extra["bankAccount"] = bank_acc
        is_advance = bool(payload.get("isAdvance")) or str(
            payload.get("receiptType") or payload.get("category") or ""
        ).upper() in ("ADVANCE", "CUSTOMER_ADVANCE", "ADVANCE_DEPOSIT")
        if str(party.party_type or "").upper() == "CUSTOMER":
            summary = _customer_summary(party)
            due = float(summary.get("totalBalanceDue") or 0)
            if not is_advance:
                if due <= 0:
                    return None, f"{party.name}'s account is already fully settled (₹0 due). Book a new order or switch to Advance Deposit."
                if amount > due + 0.01:
                    return None, f"Receipt ₹{amount:,.2f} exceeds {party.name}'s pending balance due (₹{due:,.2f})."
            remaining = Decimal(str(round(min(amount, due) if due > 0 else 0.0, 2)))
            due_applied = remaining
            advance_part = round(amount - float(due_applied), 2)
            orders_qs, invoices_qs = _customer_orders_and_invoices(party)
            invoiced_order_nos = {
                (inv.order_number or "").strip().upper()
                for inv in invoices_qs
                if (inv.order_number or "").strip()
            }
            from billing.lifecycle import amount_due
            for inv in sorted(invoices_qs, key=lambda x: (x.invoice_date or "", x.pk)):
                if remaining <= 0:
                    break
                inv_due = amount_due(inv)
                if inv_due > 0:
                    take = min(remaining, inv_due)
                    inv.paid_amount = (inv.paid_amount or Decimal("0.00")) + take
                    left_due = amount_due(inv)
                    new_st = "PAID" if left_due <= Decimal("0.01") else "PARTIAL"
                    inv.payment_status = new_st
                    inv.status = new_st
                    meta = dict(inv.metadata or {})
                    meta["advancePaid"] = float(inv.paid_amount)
                    meta["balanceDue"] = float(left_due)
                    inv.metadata = meta
                    inv.save(update_fields=["paid_amount", "payment_status", "status", "metadata", "updated_at"])
                    if inv.order_id:
                        inv_ord = inv.order
                        if inv_ord and inv_ord.is_active:
                            inv_ord.paid_amount = inv.paid_amount
                            inv_ord.balance_due = max(
                                Decimal("0.00"),
                                (inv_ord.total_amount or Decimal("0.00"))
                                - inv_ord.paid_amount
                                - (inv_ord.old_gold_adjustment or Decimal("0.00")),
                            )
                            inv_ord.save(update_fields=["paid_amount", "balance_due", "updated_at"])
                    remaining -= take
            for ord_obj in sorted(orders_qs, key=lambda x: (x.order_date or "", x.pk)):
                if remaining <= 0:
                    break
                if (ord_obj.order_number or "").strip().upper() in invoiced_order_nos:
                    continue
                if str(ord_obj.status or "").upper() == "CANCELLED":
                    continue
                ord_due = max(
                    Decimal("0.00"),
                    (ord_obj.total_amount or Decimal("0.00"))
                    - (ord_obj.paid_amount or Decimal("0.00"))
                    - (ord_obj.old_gold_adjustment or Decimal("0.00")),
                )
                if ord_due > 0:
                    take = min(remaining, ord_due)
                    ord_obj.paid_amount = (ord_obj.paid_amount or Decimal("0.00")) + take
                    ord_obj.balance_due = max(Decimal("0.00"), ord_due - take)
                    payments = list(ord_obj.payments or [])
                    payments.append({
                        "voucherNo": entry_kwargs["voucher_no"],
                        "amount": float(take),
                        "date": entry_kwargs["entry_date"],
                        "mode": pay_mode,
                        "bankAccount": bank_acc,
                        "partnerId": partner_id,
                        "source": "PARTY_RECEIPT",
                    })
                    ord_obj.payments = payments
                    ord_obj.save(update_fields=["paid_amount", "balance_due", "payments", "updated_at"])
                    remaining -= take
            if float(due_applied) > 0 and advance_part > 0:
                PartyLedgerEntry.objects.create(**{
                    **entry_kwargs,
                    "category": "CASH_RECEIVED",
                    "transaction_type": "CREDIT",
                    "amount": Decimal(str(round(float(due_applied), 2))),
                    "payment_mode": pay_mode,
                    "description": f"Due settlement ₹{float(due_applied):,.2f} from {party.name}",
                    **({"extra": rec_extra} if rec_extra else {}),
                })
                entry_kwargs.update({
                    "voucher_no": make_code("ADV"),
                    "category": "CUSTOMER_ADVANCE",
                    "transaction_type": "CREDIT",
                    "amount": Decimal(str(advance_part)),
                    "payment_mode": pay_mode,
                    "description": str(payload.get("purpose") or "").strip() or f"Advance deposit ₹{advance_part:,.2f} from {party.name}",
                    **({"extra": rec_extra} if rec_extra else {}),
                })
            elif advance_part > 0:
                entry_kwargs.update({
                    "category": "CUSTOMER_ADVANCE",
                    "transaction_type": "CREDIT",
                    "amount": Decimal(str(advance_part)),
                    "payment_mode": pay_mode,
                    "description": str(payload.get("purpose") or "").strip() or f"Advance deposit ₹{advance_part:,.2f} from {party.name}",
                    **({"extra": rec_extra} if rec_extra else {}),
                })
            else:
                entry_kwargs.update({
                    "category": "CASH_RECEIVED",
                    "transaction_type": "CREDIT",
                    "amount": Decimal(str(amount)),
                    "payment_mode": pay_mode,
                    "description": f"Received ₹{amount:,.2f} from {party.name}",
                    **({"extra": rec_extra} if rec_extra else {}),
                })
        else:
            entry_kwargs.update({
                "category": "CUSTOMER_ADVANCE" if is_advance else "CASH_RECEIVED",
                "transaction_type": "CREDIT",
                "amount": Decimal(str(amount)),
                "payment_mode": pay_mode,
                "description": str(payload.get("purpose") or "").strip() or (
                    f"Advance received ₹{amount:,.2f} from {party.name}" if is_advance else f"Received ₹{amount:,.2f} from {party.name}"
                ),
                **({"extra": rec_extra} if rec_extra else {}),
            })
    elif action in ("charge-customer-gold", "receive-customer-gold"):
        if str(party.party_type or "").upper() != "CUSTOMER":
            return None, "Customer pure gold entries are only for Customer accounts."
        from inventory.services import receive_bullion, resolve_purity_percentage

        purity_label = str(payload.get("goldPurity") or ("24K" if action == "charge-customer-gold" else "24K")).strip() or "24K"
        raw_wt = n(payload.get("rawWeightGrams", payload.get("grossWeightGrams", payload.get("goldWeightGrams"))))
        pure_wt = n(payload.get("pureGoldGrams"))
        explicit_pct = payload.get("purityPercentage")
        purity_pct = (
            resolve_purity_percentage(explicit_pct)
            if explicit_pct not in (None, "")
            else (resolve_purity_percentage(purity_label) or Decimal("99.90"))
        )
        if pure_wt <= 0 and raw_wt > 0:
            pct_val = float(purity_pct or Decimal("99.90"))
            pure_wt = round(raw_wt * pct_val / 100.0, 3) if pct_val < 99.5 else round(raw_wt, 3)
        pure_wt = round(pure_wt, 3)
        if pure_wt <= 0:
            return None, "Enter a positive pure gold weight (grams)."

        order_ref = str(payload.get("orderNumber") or "").strip()
        invoice_ref = str(payload.get("invoiceNumber") or "").strip()
        order_id_val = str(payload.get("orderId") or "").strip()

        if action == "charge-customer-gold":
            desc = str(payload.get("description") or "").strip() or (
                f"Pure gold (24K) due for {order_ref or invoice_ref or 'jewellery order'}"
            )
            entry_kwargs.update({
                "voucher_no": payload.get("voucherNo") or make_code("CGD"),
                "category": "CUSTOMER_GOLD_DUE",
                "transaction_type": "DEBIT",
                "amount": Decimal("0.00"),
                "gold_weight_grams": Decimal(str(pure_wt)),
                "net_weight_grams": Decimal(str(round(raw_wt or pure_wt, 3))),
                "gold_purity": "24K",
                "metal": "GOLD",
                "order_id": order_id_val,
                "design_number": str(payload.get("designNumber") or ""),
                "payment_mode": "Metal Due",
                "description": desc,
                "extra": {
                    "pureGoldGrams": pure_wt,
                    "sourcePurity": purity_label,
                    "sourcePurityPercentage": float(purity_pct or Decimal("99.90")),
                    "sourceNetWeightGrams": round(raw_wt or pure_wt, 3),
                    **({"orderNumber": order_ref} if order_ref else {}),
                    **({"invoiceNumber": invoice_ref} if invoice_ref else {}),
                },
            })
        else:
            inward_grams = round(raw_wt if raw_wt > 0 else pure_wt, 3)
            add_to_vault = payload.get("addToBullionVault", True) is not False
            batch = None
            if add_to_vault and inward_grams > 0:
                batch = receive_bullion(
                    inward_grams,
                    scrap=False,
                    source=f"Customer: {party.name}",
                    reference_number=order_ref or invoice_ref or entry_kwargs["voucher_no"],
                    purity_percentage=purity_pct,
                    fallback_purity=purity_pct,
                    note=f"Pure gold returned by customer {party.name}" + (f" ({order_ref})" if order_ref else ""),
                    metal="GOLD",
                )
            desc = str(payload.get("description") or "").strip() or (
                f"Pure gold (24K) returned by {party.name}"
                + (f" ({inward_grams:.3f}g @ {float(purity_pct or 99.9):.2f}%)" if abs(inward_grams - pure_wt) >= 0.001 else "")
            )
            entry_kwargs.update({
                "voucher_no": payload.get("voucherNo") or make_code("CGR"),
                "category": "CUSTOMER_GOLD_RETURN",
                "transaction_type": "CREDIT",
                "amount": Decimal("0.00"),
                "gold_weight_grams": Decimal(str(pure_wt)),
                "finished_weight_grams": Decimal(str(pure_wt)),
                "net_weight_grams": Decimal(str(inward_grams)),
                "gold_purity": "24K",
                "metal": "GOLD",
                "order_id": order_id_val,
                "payment_mode": "Pure Gold Return",
                "description": desc,
                "extra": {
                    "pureGoldGrams": pure_wt,
                    "receivedWeightGrams": inward_grams,
                    "receivedPurity": purity_label,
                    "receivedPurityPercentage": float(purity_pct or Decimal("99.90")),
                    "addedToVault": bool(batch),
                    "bullionBatchNumber": batch.batch_number if batch else "",
                    **({"orderNumber": order_ref} if order_ref else {}),
                    **({"invoiceNumber": invoice_ref} if invoice_ref else {}),
                },
            })
    elif action == "labour-bill":
        from karigar.services.labour import labour_rate_for
        gold = n(payload.get("goldWeightGrams"))
        item_type = str(payload.get("category") or payload.get("itemCategory") or "").strip()
        # A blank rate takes this karigar's rate for the item type (or the default rate).
        typed_rate = payload.get("makingRatePerGram")
        making_rate = n(typed_rate) if typed_rate not in (None, "") else labour_rate_for(party, item_type)
        making = n(payload.get("makingAmount")) or round(gold * making_rate, 2)
        setting_count = int(n(payload.get("settingStoneCount")))
        setting_rate = n(payload.get("settingRatePerStone", party.setting_rate_per_stone))
        setting = n(payload.get("settingAmount")) or round(setting_count * setting_rate, 2)
        other = n(payload.get("cadLaserCharges"))
        bill_amount = n(payload.get("totalBillAmount")) or making + setting + other
        if bill_amount <= 0:
            return None, "Labour bill must be greater than zero."
        entry_kwargs.update({
            "category": "LABOUR_MAKING_BILL",
            "transaction_type": "CREDIT",
            "amount": Decimal(str(bill_amount)),
            "making_gold_grams": Decimal(str(gold)),
            "making_rate_per_gram": Decimal(str(making_rate)),
            "making_amount": Decimal(str(making)),
            "setting_stone_count": setting_count,
            "setting_rate_per_stone": Decimal(str(setting_rate)),
            "setting_amount": Decimal(str(setting)),
            "cad_laser_charges": Decimal(str(other)),
            "description": f"Making & setting labour bill for {party.name}" + (f" ({item_type})" if item_type else ""),
        })
        if item_type:
            entry_kwargs["extra"] = {"itemCategory": item_type}
    else:
        return None, "Unknown party transaction."

    entry = PartyLedgerEntry.objects.create(**entry_kwargs)
    entry_extra = entry.extra if isinstance(entry.extra, dict) else {}
    if action in ("pay-cash", "bhav-cut") and entry_extra.get("paidByPartner"):
        from accounting.models import PartnerTransaction
        PartnerTransaction.objects.create(
            partner_id=str(entry_extra["paidByPartner"]),
            partner_name=str(entry_extra.get("paidByName") or entry_extra["paidByPartner"]),
            tx_type="POCKET_EXPENSE",
            amount=entry.amount,
            tx_date=entry.entry_date,
            status="HELD",
            description=entry.description[:300],
            extra={
                "partyLedgerId": str(entry.pk),
                "partyName": party.name,
                "paymentMode": entry.payment_mode,
                "bankAccount": entry_extra.get("bankAccount") or "",
            },
        )
    elif action == "receive-cash" and entry_extra.get("receivedByPartner"):
        from accounting.models import PartnerTransaction
        PartnerTransaction.objects.create(
            partner_id=str(entry_extra["receivedByPartner"]),
            partner_name=str(entry_extra.get("receivedByName") or entry_extra["receivedByPartner"]),
            tx_type="PERSONAL_COLLECTION",
            amount=entry.amount,
            tx_date=entry.entry_date,
            status="HELD",
            description=entry.description[:300],
            extra={
                "partyLedgerId": str(entry.pk),
                "clientName": party.name,
                "paymentMode": entry.payment_mode,
                "bankAccount": entry_extra.get("bankAccount") or "",
            },
        )
    return PartyLedgerEntrySerializer(entry).data, None


def find_or_create_customer_party(name, phone="", city="", address=""):
    """Locate an existing CUSTOMER PartyAccount by phone or name, or create one."""
    clean_name = str(name or "").strip() or "Customer"
    clean_phone = str(phone or "").strip()
    qs = PartyAccount.objects.active().filter(party_type="CUSTOMER")
    party = None
    if clean_phone:
        digits = "".join(ch for ch in clean_phone if ch.isdigit())[-10:]
        if digits:
            for cand in qs:
                cand_digits = "".join(ch for ch in str(cand.phone or "") if ch.isdigit())[-10:]
                if cand_digits and cand_digits == digits:
                    party = cand
                    break
    if party is None:
        party = qs.filter(Q(name__iexact=clean_name) | Q(firm_name__iexact=clean_name)).first()
    if party is None:
        party = PartyAccount.objects.create(
            name=clean_name,
            party_type="CUSTOMER",
            phone=clean_phone,
            city=str(city or "").strip(),
            address=str(address or "").strip(),
        )
    return party


def find_ledger_entry(identifier):
    qs = PartyLedgerEntry.objects.active()
    if str(identifier).isdigit():
        found = qs.filter(pk=int(identifier)).first()
        if found:
            return found
    return qs.filter(voucher_no=str(identifier)).first()


DEFAULT_LOSS_ALERT_PCT = 2.0


def _shop_loss_alert_pct():
    from core.services.settings import get_settings_data
    manufacturing = (get_settings_data() or {}).get("manufacturing") or {}
    return float(manufacturing.get("goldLossAlertPct") or DEFAULT_LOSS_ALERT_PCT)


def agreed_wastage_pct(party, default=None):
    """Wastage (ghat) agreed with this karigar, e.g. 3% on chains; else the shop's alert %."""
    try:
        own = float((party.extra or {}).get("wastagePercent") or 0)
    except (TypeError, ValueError):
        own = 0.0
    if own > 0:
        return own
    return _shop_loss_alert_pct() if default is None else float(default)


def material_balances(loss_alert_pct=None):
    """Per karigar: gold and diamonds issued, how each came back (in finished
    pieces, as scrap, unused), recorded loss and what they still hold.

    A karigar is flagged when recorded gold loss exceeds `loss_alert_pct` of
    the gold that has come back (finished + scrap + unused + loss); the
    default comes from settings.manufacturing.goldLossAlertPct (2%).
    """
    if loss_alert_pct is None:
        loss_alert_pct = _shop_loss_alert_pct()

    rows = []
    parties = PartyAccount.objects.active().exclude(party_type__iexact="CUSTOMER").order_by("name")
    for party in parties:
        g = {"issued": 0.0, "finished": 0.0, "scrap": 0.0, "unused": 0.0, "loss": 0.0}
        d = {"issued": 0.0, "set": 0.0, "returned": 0.0}
        silver = {"issued": 0.0, "back": 0.0, "loss": 0.0}
        for e in _party_ledger_qs(party):
            extra = e.extra or {}
            if (e.metal or "GOLD") == "SILVER":
                # Silver is reconciled on its own; it never mixes into the gold figures.
                if e.category == "GOLD_ISSUE" and e.transaction_type == "DEBIT":
                    silver["issued"] += float(e.gold_weight_grams or 0)
                elif e.category == "GOLD_RETURN":
                    silver["back"] += float(e.finished_weight_grams or 0) + float(e.scrap_weight_grams or 0) + float(extra.get("unusedGoldGrams") or 0)
                    silver["loss"] += float(e.gold_loss_grams or 0)
                    unused_dia = float(extra.get("unusedDiamondCarats") or 0)
                    d["set"] += float(e.diamond_carats or 0) - unused_dia
                    d["returned"] += unused_dia
                continue
            if e.category == "GOLD_ISSUE" and e.transaction_type == "DEBIT":
                g["issued"] += float(e.gold_weight_grams or 0)
            elif e.category == "GOLD_RETURN":
                g["finished"] += float(e.finished_weight_grams or 0)
                g["scrap"] += float(e.scrap_weight_grams or 0)
                g["unused"] += float(extra.get("unusedGoldGrams") or 0)
                g["loss"] += float(e.gold_loss_grams or 0)
                unused_dia = float(extra.get("unusedDiamondCarats") or 0)
                d["set"] += float(e.diamond_carats or 0) - unused_dia
                d["returned"] += unused_dia
            elif e.category == "DIAMOND_ISSUE" and e.transaction_type == "DEBIT":
                d["issued"] += float(e.diamond_carats or 0)
            elif e.category == "DIAMOND_RETURN":
                d["returned"] += float(e.diamond_carats or 0)
        opening_gold = float(party.opening_gold_balance_grams or 0)
        opening_dia = float(party.opening_diamond_balance_cts or 0)
        if not any(g.values()) and not any(d.values()) and not any(silver.values()) and not opening_gold and not opening_dia:
            continue
        accounted = g["finished"] + g["scrap"] + g["unused"] + g["loss"]
        loss_pct = round(g["loss"] / accounted * 100, 2) if accounted else 0.0
        allowed_pct = agreed_wastage_pct(party, loss_alert_pct)
        excess_gold = max(0.0, g["loss"] - accounted * allowed_pct / 100)
        silver_base = silver["back"] + silver["loss"]
        silver_loss_pct = round(silver["loss"] / silver_base * 100, 2) if silver_base else 0.0
        held_gold = opening_gold + g["issued"] - g["finished"] - g["scrap"] - g["unused"]
        rows.append({
            "partyId": str(party.pk),
            "name": party.name,
            "gold": {
                "openingGrams": round(opening_gold, 3),
                "issuedGrams": round(g["issued"], 3),
                "finishedGrams": round(g["finished"], 3),
                "scrapGrams": round(g["scrap"], 3),
                "unusedReturnedGrams": round(g["unused"], 3),
                "recordedLossGrams": round(g["loss"], 3),
                "lossPercent": loss_pct,
                "excessLossGrams": round(excess_gold, 3),
                # Still with the karigar: work in progress plus recorded loss.
                "heldGrams": round(held_gold, 3),
                "inProgressGrams": round(held_gold - g["loss"], 3),
            },
            "silver": {
                "issuedGrams": round(silver["issued"], 3),
                "returnedGrams": round(silver["back"], 3),
                "recordedLossGrams": round(silver["loss"], 3),
                "lossPercent": silver_loss_pct,
                "excessLossGrams": round(max(0.0, silver["loss"] - silver_base * allowed_pct / 100), 3),
                "heldGrams": round(silver["issued"] - silver["back"], 3),
            },
            "diamonds": {
                "openingCarats": round(opening_dia, 3),
                "issuedCarats": round(d["issued"], 3),
                "setInPiecesCarats": round(d["set"], 3),
                "returnedCarats": round(d["returned"], 3),
                "heldCarats": round(opening_dia + d["issued"] - d["set"] - d["returned"], 3),
            },
            # Agreed wastage for this karigar (or the shop's %): loss above it is flagged.
            "allowedWastagePercent": allowed_pct,
            "lossAlert": loss_pct > allowed_pct or silver_loss_pct > allowed_pct,
        })
    return {"lossAlertPercent": loss_alert_pct, "karigars": rows,
            "flaggedCount": sum(1 for r in rows if r["lossAlert"])}
