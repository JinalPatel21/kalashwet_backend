from django.test import SimpleTestCase

from accounting.serializers import ExpenseSerializer
from accounting.services.old_gold import summarize_vouchers


class AccountingTests(SimpleTestCase):
    def test_old_gold_summarize_vouchers(self):
        rows = [
            {
                "settlementType": "CASH_PAYOUT",
                "summary": {
                    "totalGrossWeight": 10.0,
                    "totalNetWeight": 9.5,
                    "totalFineGold": 8.702,
                    "totalValuationAmount": 65000,
                },
            },
            {
                "settlementType": "ORDER_ADJUSTMENT",
                "summary": {
                    "totalGrossWeight": 5.0,
                    "totalNetWeight": 4.8,
                    "totalFineGold": 3.6,
                    "totalValuationAmount": 27000,
                },
            },
        ]
        summary = summarize_vouchers(rows)
        self.assertEqual(summary["totalVouchersCount"], 2)
        self.assertAlmostEqual(summary["totalFineGold"], 12.302, places=3)
        self.assertEqual(summary["totalCashPaidOut"], 65000)
        self.assertEqual(summary["totalOrderAdjusted"], 27000)

    def test_expense_serializer(self):
        serializer = ExpenseSerializer(
            data={"title": "Packaging Boxes", "category": "Packaging", "amount": 2500, "date": "2026-12-01"}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(str(serializer.validated_data["expense_date"]), "2026-12-01")
