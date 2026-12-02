from datetime import date

from accounting.models import Expense
from karigar.models import PartyLedgerEntry, UpadEntry


def amt(value):
    try:
        return float(value or 0)
    except (ValueError, TypeError):
        return 0.0


def cash(value):
    return "cash" in str(value or "Cash").lower()


def build_rozmel_summary(selected_date=None, mode="ALL"):
    selected = selected_date or date.today().isoformat()
    credits = []
    debits = []

    for row in PartyLedgerEntry.objects.active():
        d = str(row.entry_date or "").split("T")[0]
        a = float(row.amount or 0)
        typ = row.transaction_type
        cat = row.category or ""
        if a <= 0 or cat == "LABOUR_MAKING_BILL":
            continue
        is_credit = typ == "CREDIT" or cat in ("CASH_RECEIVED", "ROZMEL_AAVAK")
        is_debit = typ == "DEBIT" or cat in ("CASH_PAID", "ROZMEL_JAVAK")
        if is_credit or is_debit:
            entry = {
                "id": str(row.pk),
                "voucherNo": row.voucher_no,
                "source": "PARTY_LEDGER",
                "accountName": row.party_name or "Party Account",
                "partyType": row.party_type,
                "date": d,
                "amount": a,
                "paymentMode": row.payment_mode or "Cash",
                "category": cat or ("Customer Inward" if is_credit else "Party Outward"),
                "description": row.description,
                "notes": row.notes,
                "isCash": cash(row.payment_mode),
            }
            (credits if is_credit else debits).append(entry)

    for row in Expense.objects.active():
        d = row.expense_date.isoformat()
        a = float(row.amount or 0)
        if a > 0:
            debits.append({
                "id": str(row.pk),
                "voucherNo": f"EXP-{str(row.pk)[-6:]}",
                "source": "OFFICE_EXPENSE",
                "accountName": row.paid_to or row.title or "Office Expense",
                "partyType": "EXPENSE",
                "date": d,
                "amount": a,
                "paymentMode": row.payment_mode or "Cash",
                "category": f"Expense: {row.category or 'General'}",
                "description": row.title,
                "notes": row.notes,
                "isCash": cash(row.payment_mode),
            })

    for row in UpadEntry.objects.active():
        d = str(row.entry_date or "").split("T")[0]
        a = float(row.amount or 0)
        if a > 0:
            debits.append({
                "id": str(row.pk),
                "voucherNo": row.voucher_no,
                "source": "UPAD_DRAWINGS",
                "accountName": row.person_name,
                "partyType": "PARTNER" if row.upad_type == "PARTNER_DRAWINGS" else "STAFF",
                "date": d,
                "amount": a,
                "paymentMode": row.payment_mode or "Cash",
                "category": row.upad_type,
                "description": row.purpose,
                "notes": row.notes,
                "isCash": cash(row.payment_mode),
            })

    opening_cash = sum(x["amount"] * (1 if x in credits else -1) for x in credits + debits if x["date"] < selected and x["isCash"])
    opening_bank = sum(x["amount"] * (1 if x in credits else -1) for x in credits + debits if x["date"] < selected and not x["isCash"])
    c = [x for x in credits if x["date"] == selected]
    d = [x for x in debits if x["date"] == selected]
    if mode == "CASH":
        c = [x for x in c if x["isCash"]]
        d = [x for x in d if x["isCash"]]
    elif mode == "BANK":
        c = [x for x in c if not x["isCash"]]
        d = [x for x in d if not x["isCash"]]
    dc = sum(x["amount"] for x in c if x["isCash"])
    dbank = sum(x["amount"] for x in c if not x["isCash"])
    oc = sum(x["amount"] for x in d if x["isCash"])
    ob = sum(x["amount"] for x in d if not x["isCash"])
    tc = sum(x["amount"] for x in c)
    td = sum(x["amount"] for x in d)
    dates = sorted({x["date"] for x in credits + debits if x["date"]} | {date.today().isoformat()}, reverse=True)
    return {
        "date": selected,
        "modeFilter": mode,
        "balances": {
            "opening": {"cash": opening_cash, "bank": opening_bank, "total": opening_cash + opening_bank},
            "todayInward": {"cash": dc, "bank": dbank, "total": tc},
            "todayOutward": {"cash": oc, "bank": ob, "total": td},
            "netDayMovement": tc - td,
            "closing": {
                "cash": opening_cash + dc - oc,
                "bank": opening_bank + dbank - ob,
                "total": opening_cash + opening_bank + tc - td,
            },
        },
        "aavakList": c,
        "javakList": d,
        "combinedFeed": sorted(
            [dict(x, type="AAVAK_CREDIT") for x in c] + [dict(x, type="JAVAK_DEBIT") for x in d],
            key=lambda x: x.get("id", ""),
            reverse=True,
        ),
        "availableDates": dates,
        "stats": {"aavakCount": len(c), "javakCount": len(d), "totalTransactions": len(c) + len(d)},
    }
