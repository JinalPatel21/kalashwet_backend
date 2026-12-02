from django.test import SimpleTestCase

from karigar.serializers import PartyAccountSerializer, PartyLedgerEntrySerializer
from karigar.services.parties import n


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
