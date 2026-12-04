from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from karigar.serializers import PartyAccountSerializer, PartyLedgerEntrySerializer
from karigar.services.parties import _customer_summary, bal_fields, n


class KarigarTests(SimpleTestCase):
    def test_party_serializer_and_numeric_helper(self):
        self.assertEqual(n("12.5"), 12.5)
        self.assertEqual(n(None), 0.0)
        serializer = PartyAccountSerializer(
            data={"name": "Ramesh Karigar", "partyType": "KARIGAR", "makingRatePerGram": 650}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["party_type"], "KARIGAR")

    def test_ledger_entry_serializer_validation(self):
        serializer = PartyLedgerEntrySerializer(
            data={
                "voucherNo": "KAR-001",
                "partyName": "Ramesh Karigar",
                "partyType": "KARIGAR",
                "entryDate": "2026-12-01",
                "transactionType": "DEBIT",
                "goldWeightGrams": 5.5,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["transaction_type"], "DEBIT")

    def test_customer_summary_and_bal_fields(self):
        party = SimpleNamespace(party_type="CUSTOMER")
        invoices = [
            SimpleNamespace(order_number="ORD-001", total_amount=76735.0, paid_amount=76735.0),
        ]
        orders = [
            SimpleNamespace(order_number="ORD-001", status="COMPLETED_INVOICED", total_amount=76735.0, paid_amount=76735.0),
            SimpleNamespace(order_number="ORD-002", status="IN_PRODUCTION", total_amount=25000.0, paid_amount=5000.0),
        ]
        ledgers = [
            SimpleNamespace(transaction_type="CREDIT", amount=76735.0),
        ]
        summary = _customer_summary(party, ledgers=ledgers, orders_qs=orders, invoices_qs=invoices)
        self.assertEqual(summary["totalOrdersCount"], 2)
        self.assertEqual(summary["deliveredOrdersCount"], 1)
        self.assertEqual(summary["totalInvoicesCount"], 1)
        self.assertEqual(summary["totalOrderValue"], 101735.0)
        self.assertEqual(summary["totalAdvancePaid"], 81735.0)
        self.assertEqual(summary["totalBalanceDue"], 20000.0)

        with (
            patch("karigar.services.parties.balance_for_party", return_value={"gold": 0.0, "diaCts": 0.0, "diaPcs": 0, "cash": 0.0}),
            patch("karigar.services.parties._customer_summary", return_value=summary) as mock_summary,
        ):
            fields = bal_fields(party)
        mock_summary.assert_called_once_with(party)
        self.assertEqual(fields["totalOrderValue"], 101735.0)
        self.assertEqual(fields["totalInvoicesCount"], 1)

    def test_balance_for_party_karigar_and_customer(self):
        from karigar.services.parties import balance_for_party

        karigar = SimpleNamespace(party_type="MANUFACTURER_KARIGAR")
        karigar_rows = [
            {"transaction_type": "DEBIT", "gold_weight_grams": 2.5, "diamond_carats": 0.315, "diamond_pieces": 7, "amount": 5000},
            {"transaction_type": "DEBIT", "gold_weight_grams": 0.0, "diamond_carats": 0.340, "diamond_pieces": 7, "amount": 0},
            {"transaction_type": "CREDIT", "gold_weight_grams": 1.0, "diamond_carats": 0.0, "diamond_pieces": 0, "amount": 2000},
        ]

        class _MockQS:
            def __init__(self, rows):
                self._rows = rows

            def values(self, *args):
                return self._rows

        with patch("karigar.services.parties._party_ledger_qs", return_value=_MockQS(karigar_rows)):
            bal = balance_for_party(karigar)
        self.assertEqual(bal["gold"], 1.5)
        self.assertEqual(bal["diaCts"], 0.655)
        self.assertEqual(bal["diaPcs"], 14)
        self.assertEqual(bal["cash"], 3000.0)

        customer = SimpleNamespace(party_type="CUSTOMER")
        cust_rows = [
            {"transaction_type": "CREDIT", "gold_weight_grams": 0, "diamond_carats": 0, "diamond_pieces": 0, "amount": 10000},
            {"transaction_type": "DEBIT", "gold_weight_grams": 0, "diamond_carats": 0, "diamond_pieces": 0, "amount": 4000},
        ]
        with patch("karigar.services.parties._party_ledger_qs", return_value=_MockQS(cust_rows)):
            cbal = balance_for_party(customer)
        self.assertEqual(cbal["cash"], 6000.0)
