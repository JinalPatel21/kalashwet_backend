from datetime import date
from decimal import Decimal
from django.db import transaction

from accounting.models import BusinessLoan, Expense
from accounting.serializers import BusinessLoanSerializer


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
    loan.emis_paid_count += 1
    loan.remaining_emis = max(0, loan.remaining_emis - 1)
    loan.outstanding_principal = Decimal(str(max(0, round(float(loan.outstanding_principal) - amount * 0.82))))
    if payload.get("nextDueDate"):
        loan.next_due_date = str(payload["nextDueDate"])
    loan.save()

    Expense.objects.create(
        title=f"EMI Payment for {loan.bank_or_lender}",
        category="Loan EMI",
        amount=Decimal(str(amount)),
        payment_mode=payload.get("paymentMode") or "Auto-Debit / Bank",
        paid_to=loan.bank_or_lender,
        expense_date=date.today(),
        notes=f"EMI #{loan.emis_paid_count} of {loan.tenure_months}. Remaining Principal: {loan.outstanding_principal}",
    )
    return BusinessLoanSerializer(loan).data
