from accounting.services.loans import record_loan_emi
from core.base import ERPAPIView


class LoanEmiView(ERPAPIView):
    erp_module = "loans"
    erp_permission_key = "LOANS"

    def post(self, request, pk):
        try:
            loan = record_loan_emi(pk, request.data)
        except ValueError as exc:
            return self.error(str(exc), 400)
        if not loan:
            return self.error("Loan record not found", 404)
        return self.respond(loan, f"EMI paid successfully for {loan.get('bankOrLender')}")
