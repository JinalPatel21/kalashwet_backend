from decimal import Decimal

from django.test import TestCase

from core.models import ERPRole
from core.test_high_priority import erp_client
from inventory.models import BullionStock
from karigar.models import PartyAccount, PartyLedgerEntry
from operations.models import Supplier, SupplierRateBooking


class SupplierRateBookingTests(TestCase):
    def setUp(self):
        self.client = erp_client()
        role = ERPRole.objects.get()
        role.permissions = {**role.permissions, "OPERATIONS": {"view": True, "manage": True}}
        role.save()
        self.party = PartyAccount.objects.create(name="Shree Bullion", party_type="BULLION_SUPPLIER")
        self.supplier = Supplier.objects.get(extra__partyId=str(self.party.pk))

    def book(self, grams, rate):
        res = self.client.post("/v1/operations/rate-bookings", {
            "supplierId": str(self.supplier.pk), "weightGrams": grams, "ratePerGram": rate}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        return res.data["data"]["id"]

    def test_book_twice_then_collect_and_pay_cash(self):
        first = self.book(5, 13000)
        second = self.book(3, 14000)
        self.assertEqual(BullionStock.objects.count(), 0)  # booking is not stock

        res = self.client.post("/v1/operations/rate-bookings/collect", {
            "bookingIds": [first, second], "paidAmount": 107000, "paymentMode": "Cash",
            "gstPercent": 0, "date": "2026-12-05"}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        data = res.data["data"]
        self.assertEqual((data["weightGrams"], data["averageRate"], data["total"]), (8.0, 13375.0, 107000.0))

        batch = BullionStock.objects.get()
        self.assertEqual((batch.weight_grams, batch.rate_per_gram, batch.total_purchase_cost),
                         (Decimal("8.000"), Decimal("13375.00"), Decimal("107000.00")))
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.balance_due, Decimal("0"))
        bill = PartyLedgerEntry.objects.get(party=self.party, category="PURCHASE_BILL")
        self.assertIn("5.000 g @ ₹13,000", bill.description)
        self.assertIn("3.000 g @ ₹14,000", bill.description)
        self.assertEqual(PartyLedgerEntry.objects.get(party=self.party, category="SUPPLIER_PAYMENT").amount, Decimal("107000"))
        self.assertEqual(set(SupplierRateBooking.objects.values_list("status", flat=True)), {"COLLECTED"})

        # Cannot collect twice.
        again = self.client.post("/v1/operations/rate-bookings/collect", {"bookingIds": [first]}, format="json")
        self.assertEqual(again.status_code, 400)

    def test_cancel_and_part_payment(self):
        one = self.book(2, 13000)
        cancelled = self.book(1, 13500)
        self.assertEqual(self.client.patch(f"/v1/operations/rate-bookings/{cancelled}/cancel", {}, format="json").status_code, 200)
        res = self.client.post("/v1/operations/rate-bookings/collect", {
            "bookingIds": [one], "paidAmount": 6000, "paymentMode": "Cash", "gstPercent": 3}, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        self.supplier.refresh_from_db()
        # 26,000 + 3% GST 780 = 26,780; paid 6,000 -> 20,780 due
        self.assertEqual(self.supplier.balance_due, Decimal("20780.00"))
