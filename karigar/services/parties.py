from datetime import date
from decimal import Decimal
from time import time

from django.db import transaction
from django.db.models import Q

from inventory.models import DiamondLot, JewelleryStock
from karigar.models import PartyAccount, PartyLedgerEntry
from karigar.serializers import PartyAccountSerializer, PartyLedgerEntrySerializer


def n(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _party_ledger_qs(party):
    q = Q(party=party) | Q(party_name__iexact=(party.name or "").strip())
    if (party.firm_name or "").strip():
        q |= Q(party_name__iexact=party.firm_name.strip())
    return PartyLedgerEntry.objects.active().filter(q)


def balance_for_party(party):
    entries = list(_party_ledger_qs(party).values(
        "transaction_type", "gold_weight_grams", "diamond_carats", "diamond_pieces", "amount", "category"
    ))
    is_customer = str(getattr(party, "party_type", "") or "").upper() == "CUSTOMER"
    # Dealers: the gold / stones on their purchase bills are what we bought
    # from them, so those count up (shown as "Bought" on the card).
    is_dealer = str(getattr(party, "party_type", "") or "").upper() in ("DIAMOND_SUPPLIER", "BULLION_SUPPLIER")

    def net(field, debit_positive=True):
        if debit_positive:
            return sum(float(row[field] or 0) * (-1 if row["transaction_type"] == "CREDIT" else 1) for row in entries)
        return sum(float(row[field] or 0) * (1 if row["transaction_type"] == "CREDIT" else -1) for row in entries)

    # Value of everything bought from a dealer (purchase bills incl. GST).
    # Value of everything bought from a dealer, less goods sent back (debit notes).
    bought_value = sum(float(row["amount"] or 0) for row in entries
                       if row["category"] == "PURCHASE_BILL" and row["transaction_type"] == "CREDIT") if is_dealer else 0.0
    if is_dealer:
        bought_value -= sum(float(row["amount"] or 0) for row in entries if row["category"] == "PURCHASE_RETURN")
    return {
        "boughtValue": round(bought_value, 2),
        "gold": round(net("gold_weight_grams", debit_positive=not (is_customer or is_dealer)), 3),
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


def _customer_summary(party, ledgers=None, orders_qs=None, invoices_qs=None):
    if orders_qs is None or invoices_qs is None:
        orders_qs, invoices_qs = _customer_orders_and_invoices(party)
    if ledgers is None:
        ledgers = list(_party_ledger_qs(party))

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
    total_advance_paid = round(max(paid_from_docs, credit_ledger_cash), 2)
    total_balance_due = round(max(0.0, total_order_value - total_advance_paid), 2)

    return {
        "totalOrdersCount": len(orders_qs),
        "deliveredOrdersCount": delivered_count,
        "totalInvoicesCount": len(invoices_qs),
        "totalOrderValue": total_order_value,
        "totalAdvancePaid": total_advance_paid,
        "totalBalanceDue": total_balance_due,
    }


def bal_fields(party):
    current = balance_for_party(party)
    base = {
        "currentGoldBalanceGrams": current["gold"],
        "currentDiamondBalanceCts": current["diaCts"],
        "currentDiamondBalancePcs": current["diaPcs"],
        "currentLedgerBalanceCash": current["cash"],
        "totalPurchasedValue": current.get("boughtValue", 0.0),
    }
    if str(party.party_type or "").upper() == "CUSTOMER":
        base.update(_customer_summary(party))
    return base


def balance_from_id(pk):
    party = PartyAccount.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
    if not party:
        return {"gold": 0, "diaCts": 0, "diaPcs": 0, "cash": 0}
    return balance_for_party(party)


def party_statement(party_id):
    if not str(party_id).isdigit():
        return None
    party = PartyAccount.objects.active().filter(pk=int(party_id)).first()
    if not party:
        return None

    from billing.serializers import TaxInvoiceSerializer
    from orders.utils import order_payload

    ledgers = list(_party_ledger_qs(party).order_by("entry_date", "id"))
    orders_qs, invoices_qs = _customer_orders_and_invoices(party)
    tx_rows = PartyLedgerEntrySerializer(ledgers, many=True).data

    # Include unposted customer Sales Invoices as Debit rows so T-Ledger Debit vs Credit balances accurately
    if str(party.party_type or "").upper() == "CUSTOMER":
        # A refund row names its bill too; it must not hide the bill's sale row.
        sale_debits = [row for row in tx_rows
                       if row.get("transactionType") == "DEBIT" and row.get("category") not in MONEY_BACK_CATEGORIES]
        existing_debit_refs = {str(row.get("voucherNo") or "").strip().upper() for row in sale_debits}
        existing_debit_descs = " ".join(str(row.get("description") or "").upper() for row in sale_debits)
        for inv in invoices_qs:
            inv_no = str(inv.invoice_number or "").strip()
            if inv_no and inv_no.upper() not in existing_debit_refs and inv_no.upper() not in existing_debit_descs:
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
                    "goldWeightGrams": 0,
                    "diamondCarats": 0,
                    "paymentMode": (inv.metadata or {}).get("paymentMode") or "Tax Invoice",
                    "description": f"Sales Invoice {inv_no}",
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

    balances = balance_for_party(party)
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
        "voucher_no": payload.get("voucherNo") or f"VOUCH-{int(time()) % 1000000:06d}",
        "entry_date": payload.get("date") or date.today().isoformat(),
        "party": party,
        "party_name": party.name,
        "party_type": party.party_type or "MANUFACTURER_KARIGAR",
        "notes": payload.get("notes", ""),
    }

    if action == "issue-gold":
        from inventory.services import InsufficientStock, issue_bullion
        if gross <= 0:
            return None, "Enter the gold weight to issue."
        try:
            issue_bullion(
                gross, reference_number=str(payload.get("jobCardNumber") or ""),
                note=f"Issued to {party.name}", movement_type="KARIGAR_ISSUE",
            )
        except InsufficientStock as exc:
            return None, str(exc)
        entry_kwargs.update({
            "category": "GOLD_ISSUE",
            "transaction_type": "DEBIT",
            "gold_weight_grams": Decimal(str(gross)),
            "net_weight_grams": Decimal(str(n(payload.get("netWeightGrams")) or gross)),
            "gold_purity": payload.get("goldPurity", "18K"),
            "job_card_number": payload.get("jobCardNumber", ""),
            "design_number": payload.get("designNumber", ""),
            "description": f"Issued {gross:.3f}g gold to {party.name}",
        })
    elif action == "receive-gold":
        from inventory.services import purity_for_karat, receive_bullion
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
                                      note=f"Scrap from {party.name}")
        unused_batch = receive_bullion(unused, scrap=False, source=source, reference_number=job_card,
                                       purity_percentage=payload.get("purityPercentage"),
                                       fallback_purity=purity_for_karat(payload.get("goldPurity")),
                                       note=f"Unused gold returned by {party.name}")
        entry_kwargs["extra"] = {
            "unusedGoldGrams": unused,
            "scrapBatch": scrap_batch.batch_number if scrap_batch else "",
            "unusedGoldBatch": unused_batch.batch_number if unused_batch else "",
        }
        entry_kwargs.update({
            "category": "GOLD_RETURN",
            "transaction_type": "CREDIT",
            "gold_weight_grams": Decimal(str(round(weight + scrap + unused, 3))),
            "finished_weight_grams": Decimal(str(weight)),
            "scrap_weight_grams": Decimal(str(scrap)),
            "gold_loss_grams": Decimal(str(loss)),
            "diamond_carats": Decimal(str(diamond_carats)),
            "diamond_pieces": diamond_pieces,
            "job_card_number": payload.get("jobCardNumber", ""),
            "description": f"Received finished gold from {party.name}",
        })
        if payload.get("autoAddToStock") and weight > 0:
            from inventory.services import material_sources
            materials = material_sources(job_card, diamonds_set_carats=diamond_carats) if job_card else None
            JewelleryStock.objects.create(
                sku=payload.get("sku") or f"KW-JW-{int(time()) % 100000}",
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
        if amount <= 0:
            return None, "Amount must be greater than zero."
        entry_kwargs.update({
            "category": "BHAV_CUT" if action == "bhav-cut" else "CASH_PAID",
            "transaction_type": "DEBIT",
            "amount": Decimal(str(amount)),
            "payment_mode": payload.get("paymentMode", "Cash"),
            "description": f"{'Bhav cut' if action == 'bhav-cut' else 'Paid'} ₹{amount:,.2f} to {party.name}",
        })
        if action == "bhav-cut":
            rate = n(payload.get("goldRatePerGram", payload.get("ratePerGram")))
            entry_kwargs.update({
                "gold_weight_grams": Decimal(str(round(amount / rate, 3) if rate > 0 else 0)),
                "bhav_rate_per_gram": Decimal(str(rate)),
            })
    elif action == "receive-cash":
        if amount <= 0:
            return None, "Amount must be greater than zero."
        entry_kwargs.update({
            "category": "CASH_RECEIVED",
            "transaction_type": "CREDIT",
            "amount": Decimal(str(amount)),
            "payment_mode": payload.get("paymentMode", "Cash"),
            "description": f"Received ₹{amount:,.2f} from {party.name}",
        })
    elif action == "labour-bill":
        gold = n(payload.get("goldWeightGrams"))
        making_rate = n(payload.get("makingRatePerGram", party.making_rate_per_gram))
        making = n(payload.get("makingAmount")) or round(gold * making_rate)
        setting_count = int(n(payload.get("settingStoneCount")))
        setting_rate = n(payload.get("settingRatePerStone", party.setting_rate_per_stone))
        setting = n(payload.get("settingAmount")) or round(setting_count * setting_rate)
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
            "description": f"Making & setting labour bill for {party.name}",
        })
    else:
        return None, "Unknown party transaction."

    entry = PartyLedgerEntry.objects.create(**entry_kwargs)
    return PartyLedgerEntrySerializer(entry).data, None


def find_ledger_entry(identifier):
    qs = PartyLedgerEntry.objects.active()
    if str(identifier).isdigit():
        found = qs.filter(pk=int(identifier)).first()
        if found:
            return found
    return qs.filter(voucher_no=str(identifier)).first()


DEFAULT_LOSS_ALERT_PCT = 2.0


def material_balances(loss_alert_pct=None):
    """Per karigar: gold and diamonds issued, how each came back (in finished
    pieces, as scrap, unused), recorded loss and what they still hold.

    A karigar is flagged when recorded gold loss exceeds `loss_alert_pct` of
    the gold that has come back (finished + scrap + unused + loss); the
    default comes from settings.manufacturing.goldLossAlertPct (2%).
    """
    if loss_alert_pct is None:
        from core.services.settings import get_settings_data
        manufacturing = (get_settings_data() or {}).get("manufacturing") or {}
        loss_alert_pct = float(manufacturing.get("goldLossAlertPct") or DEFAULT_LOSS_ALERT_PCT)

    rows = []
    parties = PartyAccount.objects.active().exclude(party_type__iexact="CUSTOMER").order_by("name")
    for party in parties:
        g = {"issued": 0.0, "finished": 0.0, "scrap": 0.0, "unused": 0.0, "loss": 0.0}
        d = {"issued": 0.0, "set": 0.0, "returned": 0.0}
        for e in _party_ledger_qs(party):
            extra = e.extra or {}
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
        if not any(g.values()) and not any(d.values()) and not opening_gold and not opening_dia:
            continue
        accounted = g["finished"] + g["scrap"] + g["unused"] + g["loss"]
        loss_pct = round(g["loss"] / accounted * 100, 2) if accounted else 0.0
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
                # Still with the karigar: work in progress plus recorded loss.
                "heldGrams": round(held_gold, 3),
                "inProgressGrams": round(held_gold - g["loss"], 3),
            },
            "diamonds": {
                "openingCarats": round(opening_dia, 3),
                "issuedCarats": round(d["issued"], 3),
                "setInPiecesCarats": round(d["set"], 3),
                "returnedCarats": round(d["returned"], 3),
                "heldCarats": round(opening_dia + d["issued"] - d["set"] - d["returned"], 3),
            },
            "lossAlert": loss_pct > loss_alert_pct,
        })
    return {"lossAlertPercent": loss_alert_pct, "karigars": rows,
            "flaggedCount": sum(1 for r in rows if r["lossAlert"])}
