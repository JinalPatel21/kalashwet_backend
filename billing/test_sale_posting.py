"""A bill moves stock and money: sold pieces leave stock, money received
reaches the Daily Cashbook, credits and carried order advances do not."""
from decimal import Decimal

from django.test import TestCase

from accounting.services.rozmel import build_rozmel_summary
from billing.models import TaxInvoice
from core.test_high_priority import erp_client
from inventory.models import JewelleryStock, StockMovement
from karigar.models import PartyLedgerEntry

DAY = "2026-12-07"


class ShowroomSaleTests(TestCase):
    def setUp(self):
        from core.models import ERPRole

        self.client = erp_client()
        role = ERPRole.objects.get()
        role.permissions = {**role.permissions, "BILLING": {"view": True, "manage": True}}
        role.save()
        self.ring = JewelleryStock.objects.create(
            sku="KW-R1", tag_number="T-101", title="Solitaire ring", net_weight_grams=Decimal("3"),
            diamond_carats=Decimal("0.5"), cost_price=30000, selling_price=50000, status="IN_STOCK")

    def bill(self, paid, mode="Cash", items=None, **extra):
        body = {
            "invoiceDate": DAY, "invoiceType": "NON_GST_MEMO", "applyGst": False,
            "customer": {"name": "Riya Shah", "phone": "9000000001"},
            "items": items if items is not None else [{"stockId": str(self.ring.pk), "description": "Ring", "totalAmount": 50000}],
            "advancePaid": paid, "paymentMode": mode, **extra,
        }
        res = self.client.post("/v1/billing", body, format="json")
        self.assertIn(res.status_code, (200, 201), res.content)
        return res.data["data"]

    def cash_in(self):
        return build_rozmel_summary(DAY)["balances"]["todayInward"]

    def test_cash_sale_marks_piece_sold_and_reaches_cashbook(self):
        inv = self.bill(50000)
        self.ring.refresh_from_db()
        self.assertEqual(self.ring.status, "SOLD")
        self.assertEqual(self.ring.extra["invoiceNumber"], inv["invoiceNumber"])
        self.assertTrue(StockMovement.objects.filter(movement_type="SALE", item_id=str(self.ring.pk)).exists())
        self.assertEqual(self.cash_in()["cash"], 50000.0)
        receipt = PartyLedgerEntry.objects.get(category="INVOICE_PAYMENT")
        self.assertEqual((receipt.party_name, receipt.payment_mode), ("Riya Shah", "Cash"))

    def test_same_piece_cannot_be_sold_twice(self):
        self.bill(50000)
        res = self.client.post("/v1/billing", {
            "invoiceDate": DAY, "customer": {"name": "Other"}, "advancePaid": 0,
            "items": [{"tagNumber": "t-101", "description": "Ring", "totalAmount": 50000}]}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(TaxInvoice.objects.active().count(), 1)

    def test_part_payment_then_balance_collected_later_by_upi(self):
        inv = self.bill(20000)
        self.assertEqual(self.cash_in()["cash"], 20000.0)
        res = self.client.put(f"/v1/billing/{inv['id']}", {"advancePaid": 50000, "paymentMode": "UPI"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        rows = PartyLedgerEntry.objects.filter(category="INVOICE_PAYMENT").order_by("id")
        self.assertEqual([(float(r.amount), r.payment_mode) for r in rows], [(20000.0, "Cash"), (30000.0, "UPI")])
        self.assertEqual(TaxInvoice.objects.get().payment_status, "PAID")

    def test_editing_without_payment_change_posts_nothing(self):
        inv = self.bill(50000)
        self.client.put(f"/v1/billing/{inv['id']}", {"notes": "gift wrap"}, format="json")
        self.assertEqual(PartyLedgerEntry.objects.filter(category__startswith="INVOICE_PAYMENT").count(), 1)

    def test_removing_piece_from_bill_returns_it_to_stock(self):
        inv = self.bill(0)
        self.client.put(f"/v1/billing/{inv['id']}", {
            "items": [{"description": "Plain chain", "totalAmount": 10000}]}, format="json")
        self.ring.refresh_from_db()
        self.assertEqual(self.ring.status, "IN_STOCK")
        self.assertNotIn("invoiceNumber", self.ring.extra)

    def test_deleting_bill_restores_stock_and_cashbook(self):
        inv = self.bill(50000)
        self.assertEqual(self.client.delete(f"/v1/billing/{inv['id']}").status_code, 200)
        self.ring.refresh_from_db()
        self.assertEqual(self.ring.status, "IN_STOCK")
        self.assertEqual(self.cash_in()["total"], 0.0)

    def test_old_gold_credit_is_not_cash(self):
        from accounting.models import OldGoldVoucher

        voucher = OldGoldVoucher.objects.create(total_valuation_amount=Decimal("15000"))
        self.bill(35000, metadata={"oldGoldVoucherId": str(voucher.pk), "autoApplyLinkedCredits": True})
        inv = TaxInvoice.objects.get()
        self.assertEqual(inv.paid_amount, Decimal("50000.00"))  # 35,000 cash + 15,000 old gold
        self.assertEqual(self.cash_in()["cash"], 35000.0)

    def test_order_advance_carried_to_bill_is_not_counted_again(self):
        from orders.models import ManufacturingOrder

        ManufacturingOrder.objects.create(order_number="KS-ORD-77", customer_name="Riya Shah",
                                          total_amount=50000, paid_amount=20000)
        # Bill made from the order: the form fills the 20,000 advance; customer pays 30,000 more now.
        self.bill(50000, items=[{"description": "Custom ring", "totalAmount": 50000}], orderNumber="KS-ORD-77")
        self.assertEqual(self.cash_in()["cash"], 30000.0)
