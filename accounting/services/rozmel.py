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


# Ledger entries that move gold, diamonds or a bill amount on the party's
# khata but no money: they never belong in the cashbook.
NON_CASH_CATEGORIES = {
    "LABOUR_MAKING_BILL", "GOLD_ISSUE", "GOLD_RETURN", "DIAMOND_ISSUE", "DIAMOND_RETURN",
    "FINISHED_GOODS_SALE", "PURCHASE_BILL", "PURCHASE_RETURN", "UPAD_DRAWINGS",
    "CUSTOMER_GOLD_DUE", "CUSTOMER_GOLD_RETURN",
}


def _iso(value):
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def build_rozmel_summary(selected_date=None, mode="ALL", date_from=None, date_to=None, all_dates=False):
    """Cashbook for one day, or for a range when date_from/date_to (or
    all_dates) is given. Opening balance is everything before the first day."""
    today = date.today().isoformat()
    selected = _iso(selected_date) or today
    if all_dates:
        start, end = "", today
    elif _iso(date_from) or _iso(date_to):
        start = _iso(date_from) or _iso(date_to)
        end = _iso(date_to) or start
        if start > end:
            start, end = end, start
    else:
        start = end = selected
    credits = []
    debits = []

    for row in PartyLedgerEntry.objects.active():
        d = str(row.entry_date or "").split("T")[0]
        a = float(row.amount or 0)
        typ = row.transaction_type
        cat = row.category or ""
        row_extra = row.extra if isinstance(row.extra, dict) else {}
        # Funds held in or paid from a partner's personal account stay in Partner Khata until settled
        if row_extra.get("receivedByPartner") or row_extra.get("paidByPartner"):
            continue
        if a <= 0 or cat in NON_CASH_CATEGORIES:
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
                "bankAccount": "" if cash(row.payment_mode) else (row_extra.get("bankAccount") or ""),
                "category": cat or ("Customer Inward" if is_credit else "Party Outward"),
                "description": row.description,
                "notes": row.notes,
                "isCash": cash(row.payment_mode),
            }
            (credits if is_credit else debits).append(entry)

    for row in Expense.objects.active():
        row_extra = row.extra if isinstance(row.extra, dict) else {}
        if row_extra.get("paidByPartner"):
            continue
        d = row.expense_date.isoformat()
        a = float(row.amount or 0)
        if a > 0:
            debits.append({
                "id": str(row.pk),
                "voucherNo": f"EXP-{str(row.pk)[-6:]}",
                "source": "OFFICE_EXPENSE",
                "accountName": row.paid_to or row.title or "Office Expense",
                "paidTo": row.paid_to or "",
                "partyType": "EXPENSE",
                "date": d,
                "amount": a,
                "paymentMode": row.payment_mode or "Cash",
                "bankAccount": "" if cash(row.payment_mode) else (row_extra.get("bankAccount") or ""),
                "category": f"Expense: {row.category or 'General'}",
                "description": row.title,
                "notes": row.notes,
                "isCash": cash(row.payment_mode),
            })

    for row in UpadEntry.objects.active():
        row_extra = row.extra if isinstance(row.extra, dict) else {}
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
                "bankAccount": "" if cash(row.payment_mode) else (row_extra.get("bankAccount") or ""),
                "category": row.upad_type,
                "description": row.purpose,
                "notes": row.notes,
                "isCash": cash(row.payment_mode),
            })

    credit_ids = {id(x) for x in credits}
    opening_cash = sum(x["amount"] * (1 if id(x) in credit_ids else -1) for x in credits + debits if x["date"] < start and x["isCash"])
    opening_bank = sum(x["amount"] * (1 if id(x) in credit_ids else -1) for x in credits + debits if x["date"] < start and not x["isCash"])
    in_range = lambda x: start <= x["date"] <= end  # noqa: E731
    c = [x for x in credits if in_range(x)]
    d = [x for x in debits if in_range(x)]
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
        "date": selected if start == end else end,
        "range": {"from": start, "to": end, "all": bool(all_dates), "singleDay": start == end},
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
            key=lambda x: (x.get("date", ""), x.get("id", "")),
            reverse=True,
        ),
        "availableDates": dates,
        "stats": {"aavakCount": len(c), "javakCount": len(d), "totalTransactions": len(c) + len(d)},
    }
