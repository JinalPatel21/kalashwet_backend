from datetime import date
from decimal import Decimal
from django.db import transaction

from accounting.models import BusinessLoan, Expense
from accounting.serializers import BusinessLoanSerializer

# An EMI is split into interest (a business expense) and principal (paying
# back borrowed money: cash out, but not a cost). Profit reports skip the
# principal category; the cashbook and cash-flow reports still count it.
LOAN_INTEREST_CATEGORY = "Loan Interest"
LOAN_PRINCIPAL_CATEGORY = "Loan Principal Repayment"
CENT = Decimal("0.01")


def split_emi(outstanding, annual_rate_percent, amount):
    """(interest, principal) for one monthly payment on a reducing-balance loan."""
    outstanding = max(Decimal("0"), Decimal(str(outstanding)))
    amount = max(Decimal("0"), Decimal(str(amount)))
    interest = (outstanding * Decimal(str(annual_rate_percent or 0)) / Decimal("1200")).quantize(CENT)
    interest = min(interest, amount)
    principal = min(outstanding, amount - interest)
    return interest, principal


def num(value, default=0):
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


@transaction.atomic
def record_loan_emi(loan_id, payload):
    if not str(loan_id).isdigit():
        return None
    loan = BusinessLoan.objects.active().select_for_update().filter(pk=int(loan_id)).first()
    if loan is None:
        return None

    amount = num(payload.get("paidAmount"), float(loan.monthly_emi_amount))
    if amount <= 0:
        raise ValueError("EMI amount must be greater than zero.")
    # Interest accrues on the balance still owed; the rest repays principal.
    # (A fixed share of every payment was treated as principal before, which
    # misstated the balance on every loan whose rate wasn't exactly that.)
    interest, principal = split_emi(loan.outstanding_principal, loan.interest_rate_percent, amount)
    loan.emis_paid_count += 1
    loan.remaining_emis = max(0, loan.remaining_emis - 1)
    loan.outstanding_principal = (Decimal(str(loan.outstanding_principal)) - principal).quantize(CENT)
    if loan.outstanding_principal <= 0:
        loan.outstanding_principal = Decimal("0.00")
        loan.remaining_emis = 0
        loan.status = "CLOSED"
    if payload.get("nextDueDate"):
        loan.next_due_date = str(payload["nextDueDate"])
    loan.save()

    note = (f"EMI #{loan.emis_paid_count} of {loan.tenure_months}: interest {interest}, principal {principal}. "
            f"Remaining principal: {loan.outstanding_principal}")
    raw_pid = str(payload.get("partnerId") or "").strip()
    pay_mode = payload.get("paymentMode") or "Auto-Debit / Bank"
    exp_extra = {"partnerId": raw_pid, "paidByPartner": raw_pid} if raw_pid else {}
    common = {
        "payment_mode": pay_mode,
        "paid_to": loan.bank_or_lender,
        "expense_date": date.today(),
        "notes": note,
        "extra": exp_extra,
    }
    if interest > 0:
        Expense.objects.create(title=f"EMI interest - {loan.bank_or_lender}", category=LOAN_INTEREST_CATEGORY,
                               amount=interest, **common)
    if principal > 0:
        Expense.objects.create(title=f"EMI principal - {loan.bank_or_lender}", category=LOAN_PRINCIPAL_CATEGORY,
                               amount=principal, **common)
    if raw_pid:
        from accounting.services.partners import record_partner_cashflow
        record_partner_cashflow(
            raw_pid, "POCKET_EXPENSE", Decimal(str(amount)), date.today().isoformat(),
            f"Loan EMI #{loan.emis_paid_count} - {loan.bank_or_lender}",
            extra={"loanId": str(loan.pk), "paymentMode": pay_mode},
        )
    return BusinessLoanSerializer(loan).data
