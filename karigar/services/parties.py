from datetime import date
from decimal import Decimal
from time import time

from django.db import transaction
from django.db.models import Q

from inventory.models import BullionStock, DiamondLot, JewelleryStock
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
        "transaction_type", "gold_weight_grams", "diamond_carats", "diamond_pieces", "amount"
    ))
    is_customer = str(getattr(party, "party_type", "") or "").upper() == "CUSTOMER"

    def net(field, debit_positive=True):
        if debit_positive:
            return sum(float(row[field] or 0) * (-1 if row["transaction_type"] == "CREDIT" else 1) for row in entries)
        return sum(float(row[field] or 0) * (1 if row["transaction_type"] == "CREDIT" else -1) for row in entries)

    return {
        "gold": round(net("gold_weight_grams", debit_positive=not is_customer), 3),
        "diaCts": round(net("diamond_carats", debit_positive=not is_customer), 3),
        "diaPcs": int(net("diamond_pieces", debit_positive=not is_customer)),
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

    total_order_value = round(
        sum(float(inv.total_amount or 0) for inv in invoices_qs)
        + sum(float(o.total_amount or 0) for o in uninvoiced_orders),
        2,
    )
    paid_from_docs = round(
        sum(float(inv.paid_amount or 0) for inv in invoices_qs)
        + sum(float(o.paid_amount or 0) for o in uninvoiced_orders),
        2,
    )
    credit_ledger_cash = round(
        sum(float(e.amount or 0) for e in ledgers if str(e.transaction_type or "").upper() == "CREDIT"),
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
        existing_debit_refs = {
            str(row.get("voucherNo") or "").strip().upper()
            for row in tx_rows
            if row.get("transactionType") == "DEBIT"
        }
        existing_debit_descs = " ".join(
            str(row.get("description") or "").upper()
            for row in tx_rows
            if row.get("transactionType") == "DEBIT"
        )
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
    action = {"issue-metal": "issue-gold", "return-metal": "receive-gold"}.get(action, action)
    party = PartyAccount.objects.active().filter(pk=int(party_id)).first() if str(party_id).isdigit() else None
    if not party:
        return None, "Party not found."

    amount = n(payload.get("amount"))
    gross = n(payload.get("grossWeightGrams", payload.get("goldWeightGrams")))
    diamond_carats = n(payload.get("diamondCarats"))
    diamond_pieces = int(n(payload.get("diamondPieces")))

    entry_kwargs = {
        "voucher_no": payload.get("voucherNo") or f"VOUCH-{int(time()) % 1000000:06d}",
        "entry_date": payload.get("date") or date.today().isoformat(),
        "party": party,
        "party_name": party.name,
        "party_type": party.party_type or "MANUFACTURER_KARIGAR",
        "notes": payload.get("notes", ""),
    }

    if action == "issue-gold":
        bullion_qs = BullionStock.objects.active().select_for_update().exclude(status__in=["EXHAUSTED", "SOLD"])
        available = sum(float(lot.weight_grams or lot.fine_weight_grams or 0) for lot in bullion_qs)
        if gross <= 0 or gross > available:
            return None, f"Insufficient available gold stock. Available: {available:.3f} g."
        remaining = gross
        for lot in bullion_qs:
            lot_wt = float(lot.weight_grams or lot.fine_weight_grams or 0)
            take = min(remaining, lot_wt)
            if take > 0:
                new_wt = round(lot_wt - take, 3)
                lot.weight_grams = Decimal(str(new_wt))
                lot.fine_weight_grams = Decimal(str(new_wt))
                if new_wt <= 0:
                    lot.status = "EXHAUSTED"
                lot.save(update_fields=["weight_grams", "fine_weight_grams", "status", "updated_at"])
                remaining -= take
            if remaining <= 0:
                break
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
        weight = n(payload.get("finishedWeightGrams", payload.get("grossWeightGrams")))
        scrap = n(payload.get("scrapWeightGrams"))
        loss = n(payload.get("goldLossGrams"))
        issued = n(payload.get("issuedWeightGrams"))
        if weight < 0 or scrap < 0 or loss < 0:
            return None, "Weights cannot be negative."
        if issued > 0 and weight + scrap + loss > issued * 1.1:
            return None, "Received, scrap, and loss weight exceed the issued weight."
        entry_kwargs.update({
            "category": "GOLD_RETURN",
            "transaction_type": "CREDIT",
            "gold_weight_grams": Decimal(str(round(weight + scrap, 3))),
            "finished_weight_grams": Decimal(str(weight)),
            "scrap_weight_grams": Decimal(str(scrap)),
            "gold_loss_grams": Decimal(str(loss)),
            "diamond_carats": Decimal(str(diamond_carats)),
            "diamond_pieces": diamond_pieces,
            "job_card_number": payload.get("jobCardNumber", ""),
            "description": f"Received finished gold from {party.name}",
        })
        if payload.get("autoAddToStock") and weight > 0:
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
                cost_price=Decimal(str(n(payload.get("costPrice")))),
                status="IN_STOCK",
            )
    elif action == "issue-diamonds":
        requested = diamond_carats
        lot_id = payload.get("lotId") or payload.get("diamondLotId")
        diamonds_qs = DiamondLot.objects.active().select_for_update().exclude(status__in=["EXHAUSTED", "SOLD"])
        lot = None
        if lot_id:
            q = Q(lot_number=str(lot_id))
            if str(lot_id).isdigit():
                q |= Q(pk=int(lot_id))
            lot = diamonds_qs.filter(q).first()
        available = float(lot.available_carats or 0) if lot else sum(float(d.available_carats or 0) for d in diamonds_qs)
        if requested <= 0 or requested > available:
            return None, f"Insufficient available diamond stock. Available: {available:.3f} ct."
        if lot:
            lot.available_carats = Decimal(str(round(float(lot.available_carats) - requested, 3)))
            lot.available_pieces = max(0, int(lot.available_pieces) - diamond_pieces)
            if lot.available_carats <= 0:
                lot.status = "EXHAUSTED"
            lot.save(update_fields=["available_carats", "available_pieces", "status", "updated_at"])
        else:
            remaining = requested
            for d_lot in diamonds_qs:
                avail = float(d_lot.available_carats or 0)
                take = min(remaining, avail)
                d_lot.available_carats = Decimal(str(round(avail - take, 3)))
                if d_lot.available_carats <= 0:
                    d_lot.status = "EXHAUSTED"
                d_lot.save(update_fields=["available_carats", "status", "updated_at"])
                remaining -= take
                if remaining <= 0:
                    break
        entry_kwargs.update({
            "category": "DIAMOND_ISSUE",
            "transaction_type": "DEBIT",
            "diamond_carats": Decimal(str(requested)),
            "diamond_pieces": diamond_pieces,
            "lot_id": str(lot_id or ""),
            "job_card_number": payload.get("jobCardNumber", ""),
            "description": f"Issued {requested:.3f} ct diamonds to {party.name}",
        })
    elif action == "receive-diamonds":
        entry_kwargs.update({
            "category": "DIAMOND_RETURN",
            "transaction_type": "CREDIT",
            "diamond_carats": Decimal(str(diamond_carats)),
            "diamond_pieces": diamond_pieces,
            "description": f"Received {diamond_carats:.3f} ct diamonds from {party.name}",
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
