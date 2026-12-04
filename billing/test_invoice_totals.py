from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from billing.models import TaxInvoice
from billing.serializers import TaxInvoiceSerializer

DESK_PAYLOAD = {
    "customer": {"name": "Desk Client"},
    "gstRate": 3,
    "placeOfSupply": "24-Gujarat",
    "items": [{
        "netWeightGrams": 4.25, "goldRatePerGram": 9800,
        "diamondCarats": 0.5, "diamondRatePerCarat": 40000,
        "makingCharges": 6000, "totalAmount": 999,
    }],
    "otherCharges": [{"title": "Box", "amount": 500}],
    "advancePaid": 10000,
    "paymentMode": "UPI",
}
# gold 41650 + diamond 20000 + making 6000 + box 500 = 68150; GST 3% = 2045


def create(data):
    serializer = TaxInvoiceSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.save()


@mock.patch("core.services.sequences.next_invoice_number")
class InvoiceTotalsTests(TestCase):
    def setUp(self):
        self.counter = 0

    def _numbered(self):
        self.counter += 1
        return f"T-{self.counter:05d}"

    def test_desk_invoice_totals_computed_on_server(self, seq):
        seq.side_effect = lambda *a: self._numbered()
        inv = create(DESK_PAYLOAD)
        self.assertEqual(inv.taxable_amount, Decimal("68150.00"))
        self.assertEqual(inv.gst_amount, Decimal("2045.00"))
        self.assertEqual(inv.total_amount, Decimal("70195.00"))
        self.assertEqual(inv.payment_status, "PARTIAL")
        data = TaxInvoiceSerializer(inv).data
        self.assertEqual((data["cgstAmount"], data["sgstAmount"], data["igstAmount"]), (1023.0, 1022.0, 0.0))
        self.assertEqual(data["balanceDue"], 60195.0)
        self.assertEqual(inv.items[0]["totalAmount"], 67650.0)  # client's 999 replaced

    def test_client_total_ignored_for_priced_items(self, seq):
        seq.side_effect = lambda *a: self._numbered()
        inv = create({**DESK_PAYLOAD, "totalAmount": 1, "grandTotal": 1, "gstAmount": 0})
        self.assertEqual(inv.total_amount, Decimal("70195.00"))

    def test_inter_state_uses_igst(self, seq):
        seq.side_effect = lambda *a: self._numbered()
        data = TaxInvoiceSerializer(create({**DESK_PAYLOAD, "placeOfSupply": "27-Maharashtra"})).data
        self.assertEqual((data["cgstAmount"], data["igstAmount"]), (0.0, 2045.0))

    def test_non_gst_memo_without_gst(self, seq):
        seq.side_effect = lambda *a: self._numbered()
        inv = create({**DESK_PAYLOAD, "invoiceType": "NON_GST_MEMO", "applyGst": False})
        self.assertEqual((inv.gst_amount, inv.total_amount), (Decimal("0.00"), Decimal("68150.00")))

    def test_inclusive_total_is_split(self, seq):
        seq.side_effect = lambda *a: self._numbered()
        inv = create({"customerName": "Web", "totalAmount": 10300, "advancePaid": 10300,
                      "items": [{"description": "Ring", "totalAmount": 10300}]})
        self.assertEqual((inv.taxable_amount, inv.gst_amount, inv.total_amount),
                         (Decimal("10000.00"), Decimal("300.00"), Decimal("10300.00")))
        self.assertEqual(inv.payment_status, "PAID")

    def test_pmla_check_now_sees_real_total(self, seq):
        seq.side_effect = lambda *a: self._numbered()
        big = {**DESK_PAYLOAD, "items": [{**DESK_PAYLOAD["items"][0], "netWeightGrams": 30}],
               "metadata": {"enforcePmlaPan": True}}
        serializer = TaxInvoiceSerializer(data=big)
        serializer.is_valid(raise_exception=True)
        with self.assertRaises(Exception):
            serializer.save()
        self.assertFalse(TaxInvoice.objects.exists())

    def test_edit_cannot_change_invoice_number(self, seq):
        seq.side_effect = lambda *a: self._numbered()
        inv = create(DESK_PAYLOAD)
        serializer = TaxInvoiceSerializer(inv, data={"invoiceNumber": "HACKED-1"}, partial=True)
        serializer.is_valid(raise_exception=True)
        self.assertEqual(serializer.save().invoice_number, inv.invoice_number)

    def test_fix_command_repairs_zero_invoices(self, seq):
        broken = TaxInvoice.objects.create(
            invoice_number="OLD-1", total_amount=0, paid_amount=Decimal("10000"), gst_rate=3,
            payment_status="PARTIAL", status="PARTIAL",
            items=DESK_PAYLOAD["items"], metadata={"otherCharges": DESK_PAYLOAD["otherCharges"],
                                                   "placeOfSupply": "24-Gujarat"},
        )
        out = StringIO()
        call_command("fix_invoice_totals", stdout=out)
        broken.refresh_from_db()
        self.assertEqual(broken.total_amount, Decimal("0.00"))  # dry run writes nothing
        call_command("fix_invoice_totals", "--apply", stdout=out)
        broken.refresh_from_db()
        self.assertEqual(broken.total_amount, Decimal("70195.00"))
        self.assertEqual(broken.gst_amount, Decimal("2045.00"))
        self.assertEqual(broken.payment_status, "PARTIAL")
        self.assertEqual(broken.metadata["balanceDue"], 60195.0)
        self.assertIn("totalsCorrection", broken.metadata)
