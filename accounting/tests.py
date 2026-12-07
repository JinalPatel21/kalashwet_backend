from django.test import SimpleTestCase, TestCase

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


class RozmelPeriodTests(TestCase):
    def setUp(self):
        from karigar.models import PartyLedgerEntry

        def entry(no, day, amount, typ, cat, mode="Cash"):
            PartyLedgerEntry.objects.create(voucher_no=no, party_name="P", party_type="CUSTOMER", entry_date=day,
                                            amount=amount, transaction_type=typ, category=cat, payment_mode=mode)

        entry("R1", "2026-11-01", 1000, "CREDIT", "CASH_RECEIVED")
        entry("R2", "2026-11-03", 500, "CREDIT", "CASH_RECEIVED", "UPI")
        entry("P1", "2026-11-04", 200, "DEBIT", "CASH_PAID")
        entry("R3", "2026-11-06", 300, "CREDIT", "CASH_RECEIVED")
        # Labour owed to a karigar on receiving finished gold: not money.
        entry("K1", "2026-11-04", 815, "CREDIT", "GOLD_RETURN")

    def test_single_day_skips_non_cash_entries(self):
        from accounting.services.rozmel import build_rozmel_summary

        day = build_rozmel_summary("2026-11-04")
        self.assertEqual([x["voucherNo"] for x in day["aavakList"]], [])
        self.assertEqual(day["balances"]["opening"]["total"], 1500)
        self.assertEqual(day["balances"]["closing"]["total"], 1300)

    def test_range_and_all(self):
        from accounting.services.rozmel import build_rozmel_summary

        r = build_rozmel_summary(date_from="2026-11-02", date_to="2026-11-04")
        self.assertEqual(r["range"], {"from": "2026-11-02", "to": "2026-11-04", "all": False, "singleDay": False})
        self.assertEqual(r["balances"]["opening"]["total"], 1000)
        self.assertEqual(r["balances"]["todayInward"]["total"], 500)
        self.assertEqual(r["balances"]["todayOutward"]["total"], 200)
        self.assertEqual(r["balances"]["closing"]["total"], 1300)
        everything = build_rozmel_summary(all_dates=True)
        self.assertEqual(everything["balances"]["opening"]["total"], 0)
        self.assertEqual(everything["balances"]["closing"]["total"], 1600)
        self.assertEqual(everything["stats"]["totalTransactions"], 4)
