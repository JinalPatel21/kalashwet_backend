from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services.rozmel import build_rozmel_summary
from billing.models import TaxInvoice
from core.models import LiveMetalRate
from inventory.models import BullionStock
from karigar.models import PartyAccount, PartyLedgerEntry
from karigar.services.parties import material_balances, party_statement, record_party_action
from orders.models import ManufacturingOrder
from user.models import User


class CustomerPureGoldLedgerTests(TestCase):
    def setUp(self):
        LiveMetalRate.objects.create(
            key="default",
            gold_24k=Decimal("10000"),
            gold_22k=Decimal("9160"),
            gold_18k=Decimal("7500"),
            gold_14k=Decimal("5850"),
            gold_10k=Decimal("4170"),
            silver=Decimal("100"),
            moissanite_per_carat=Decimal("500"),
            lab_grown_per_carat=Decimal("5000"),
            natural_diamond_per_carat=Decimal("50000"),
        )
        self.staff = User.objects.create_user(
            email="owner@kalashwet.test",
            name="Owner",
            password="Strong-Password-123",
            is_staff=True,
            is_superuser=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.staff)
        self.customer = PartyAccount.objects.create(
            name="Dharitri",
            party_type="CUSTOMER",
            phone="8788069943",
            city="Bhavnagar",
        )
        self.order = ManufacturingOrder.objects.create(
            order_number="KS-ORD-TEST-001",
            status="IN_STOCK",
            order_date="2026-12-11",
            customer_name="Dharitri",
            customer_phone="8788069943",
            purity="14K",
            total_amount=Decimal("0.00"),
            paid_amount=Decimal("20000.00"),
            balance_due=Decimal("0.00"),
            workflow={
                "factoryData": {
                    "returnedGoldWeight": 4.564,
                    "returnedPurity": "14K",
                    "returnedPurityPercentage": 59.5,
                    "returnedFineGrams": 2.716,
                    "goldMakingCharges": 4107.6,
                    "diamondCarats": 1.73,
                    "diamondPieces": 18,
                    "diamondItems": [
                        {
                            "lotNumber": "LOT-1302",
                            "shape": "Round Brilliant",
                            "carats": 1.73,
                            "pieces": 18,
                            "ratePerCarat": 5000,
                            "amount": 8650,
                        }
                    ],
                }
            },
            metadata={"specs": {"purity": "14K", "netWeightGrams": 4.564}},
        )

    def test_record_order_pure_gold_due_and_customer_return(self):
        resp = self.client.post(
            f"/v1/manufacturing-orders/{self.order.pk}/record-gold-due",
            {"date": "2026-12-11"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["data"]["goldSettlement"]["pureGoldGrams"], 2.716)

        # Before invoicing, CUSTOMER_GOLD_DUE appears on its own DEBIT row.
        stmt_pre = party_statement(self.customer.pk)
        self.assertEqual(stmt_pre["balances"]["gold"], -2.716)
        self.assertIn("CUSTOMER_GOLD_DUE", {tx["category"] for tx in stmt_pre["transactions"]})

        # Invoice generated in PURE_GOLD_RETURN mode bills gold at Rs.0/g.
        inv_resp = self.client.post(
            f"/v1/manufacturing-orders/{self.order.pk}/generate-invoice",
            {"goldSettlementMode": "PURE_GOLD_RETURN", "invoiceDate": "2026-12-11"},
            format="json",
        )
        self.assertEqual(inv_resp.status_code, 200, inv_resp.content)
        inv = TaxInvoice.objects.get(order=self.order)
        self.assertEqual(inv.items[0]["goldRatePerGram"], 0)
        self.assertEqual(inv.items[0]["goldValue"], 0)

        # Once invoiced, gold due + invoice rupee amount merge onto ONE FINISHED_GOODS_SALE DEBIT line.
        stmt = party_statement(self.customer.pk)
        self.assertEqual(stmt["balances"]["gold"], -2.716)
        debit_rows = [tx for tx in stmt["transactions"] if tx["transactionType"] == "DEBIT"]
        self.assertEqual(len(debit_rows), 1)
        self.assertEqual(debit_rows[0]["category"], "FINISHED_GOODS_SALE")
        self.assertEqual(debit_rows[0]["goldWeightGrams"], 2.716)
        self.assertEqual(debit_rows[0]["amount"], float(inv.total_amount))

        # Customer gold entries never leak into Karigar material reconciliation or Cashbook.
        self.assertEqual(material_balances()["karigars"], [])
        rozmel = build_rozmel_summary(selected_date="2026-12-11")
        rozmel_cats = {x["category"] for x in rozmel["aavakList"] + rozmel["javakList"]}
        self.assertNotIn("CUSTOMER_GOLD_DUE", rozmel_cats)

        # Customer returns 2.716g pure 24K gold -> balance settles to 0 and BullionStock increases.
        ret_resp = self.client.post(
            f"/v1/karigars/{self.customer.pk}/receive-customer-gold",
            {
                "rawWeightGrams": 2.716,
                "goldPurity": "24K",
                "purityPercentage": 99.9,
                "pureGoldGrams": 2.716,
                "orderNumber": self.order.order_number,
                "date": "2026-12-12",
                "addToBullionVault": True,
            },
            format="json",
        )
        self.assertEqual(ret_resp.status_code, 201, ret_resp.content)
        self.assertEqual(ret_resp.data["balances"]["gold"], 0.0)
        self.assertTrue(
            BullionStock.objects.active()
            .filter(supplier_name="Customer: Dharitri", weight_grams=Decimal("2.716"))
            .exists()
        )

    def test_zero_rate_invoice_auto_posts_and_clears_pure_gold_due(self):
        create_resp = self.client.post(
            "/v1/billing",
            {
                "invoiceType": "TAX_INVOICE",
                "invoiceDate": "2026-12-11",
                "customer": {"name": "Meera Patel", "phone": "9898989898", "partyType": "B2C"},
                "items": [
                    {
                        "designNumber": "LR-PURE-01",
                        "description": "Custom 14K Ring",
                        "goldPurity": "14K",
                        "tunch": 59.5,
                        "netWeightGrams": 4.564,
                        "goldRate24k": 0,
                        "goldRatePerGram": 0,
                        "makingCharges": 4107.6,
                    }
                ],
                "advancePaid": 0,
            },
            format="json",
        )
        self.assertEqual(create_resp.status_code, 201, create_resp.content)
        inv_id = create_resp.data["data"]["id"]
        self.assertEqual(create_resp.data["data"]["goldSettlementMode"], "PURE_GOLD_RETURN")
        self.assertEqual(create_resp.data["data"]["pureGoldDueGrams"], 2.716)

        party = PartyAccount.objects.active().get(name="Meera Patel")
        stmt = party_statement(party.pk)
        self.assertEqual(stmt["balances"]["gold"], -2.716)
        debit_rows = [tx for tx in stmt["transactions"] if tx["transactionType"] == "DEBIT"]
        self.assertEqual(len(debit_rows), 1)
        self.assertEqual(debit_rows[0]["goldWeightGrams"], 2.716)

        # Switching gold rate above 0 automatically removes the invoice-created gold debit.
        update_resp = self.client.put(
            f"/v1/billing/{inv_id}",
            {
                "items": [
                    {
                        "designNumber": "LR-PURE-01",
                        "description": "Custom 14K Ring",
                        "goldPurity": "14K",
                        "tunch": 59.5,
                        "netWeightGrams": 4.564,
                        "goldRate24k": 10000,
                        "goldRatePerGram": 5950,
                        "makingCharges": 4107.6,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(update_resp.status_code, 200, update_resp.content)
        self.assertEqual(update_resp.data["data"]["goldSettlementMode"], "CASH")
        self.assertEqual(party_statement(party.pk)["balances"]["gold"], 0.0)

    def test_editing_invoice_with_existing_order_gold_due_does_not_duplicate(self):
        self.client.post(
            f"/v1/manufacturing-orders/{self.order.pk}/record-gold-due",
            {"date": "2026-12-11"},
            format="json",
        )
        inv_resp = self.client.post(
            f"/v1/manufacturing-orders/{self.order.pk}/generate-invoice",
            {"goldSettlementMode": "PURE_GOLD_RETURN", "invoiceDate": "2026-12-11"},
            format="json",
        )
        self.assertEqual(inv_resp.status_code, 200, inv_resp.content)
        inv = TaxInvoice.objects.get(order=self.order)

        edit_resp = self.client.put(
            f"/v1/billing/{inv.pk}",
            {
                "items": [
                    {
                        **inv.items[0],
                        "tunch": 59.5,
                        "goldRate24k": 0,
                        "goldRatePerGram": 0,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(edit_resp.status_code, 200, edit_resp.content)
        self.assertEqual(
            PartyLedgerEntry.objects.active().filter(category="CUSTOMER_GOLD_DUE", party=self.customer).count(),
            1,
        )
        self.assertEqual(party_statement(self.customer.pk)["balances"]["gold"], -2.716)

    def test_invoice_rupee_round_off_half_up_threshold(self):
        # 100.50 -> +0.50 round off -> 101; 100.49 -> -0.49 round off -> 100 (non-GST 0% tax)
        up_resp = self.client.post(
            "/v1/billing",
            {
                "invoiceType": "NON_GST_MEMO",
                "applyGst": False,
                "invoiceDate": "2026-12-11",
                "customer": {"name": "Round Up Client", "phone": "9876543210", "partyType": "B2C"},
                "items": [
                    {
                        "designNumber": "LR-RND-UP",
                        "description": "Round Up Item",
                        "goldPurity": "18K",
                        "netWeightGrams": 1,
                        "goldRatePerGram": 100.50,
                        "makingCharges": 0,
                    }
                ],
                "advancePaid": 0,
            },
            format="json",
        )
        self.assertEqual(up_resp.status_code, 201, up_resp.content)
        self.assertEqual(up_resp.data["data"]["rawTotal"], 100.50)
        self.assertEqual(up_resp.data["data"]["roundOff"], 0.50)
        self.assertEqual(up_resp.data["data"]["totalAmount"], 101.0)
        self.assertEqual(up_resp.data["data"]["grandTotal"], 101.0)

        down_resp = self.client.post(
            "/v1/billing",
            {
                "invoiceType": "NON_GST_MEMO",
                "applyGst": False,
                "invoiceDate": "2026-12-11",
                "customer": {"name": "Round Down Client", "phone": "9876543211", "partyType": "B2C"},
                "items": [
                    {
                        "designNumber": "LR-RND-DN",
                        "description": "Round Down Item",
                        "goldPurity": "18K",
                        "netWeightGrams": 1,
                        "goldRatePerGram": 100.49,
                        "makingCharges": 0,
                    }
                ],
                "advancePaid": 0,
            },
            format="json",
        )
        self.assertEqual(down_resp.status_code, 201, down_resp.content)
        self.assertEqual(down_resp.data["data"]["rawTotal"], 100.49)
        self.assertEqual(down_resp.data["data"]["roundOff"], -0.49)
        self.assertEqual(down_resp.data["data"]["totalAmount"], 100.0)
        self.assertEqual(down_resp.data["data"]["grandTotal"], 100.0)

    def test_new_booked_order_uses_short_sequential_number(self):
        resp = self.client.post(
            "/v1/manufacturing-orders",
            {
                "date": "2026-12-11",
                "customer": {"name": "Asha Patel", "phone": "9876543219"},
                "title": "18K Ring",
                "purity": "18K",
                "specs": {"purity": "18K", "netWeightGrams": 3.2},
                "financials": {"totalAmount": 25000, "advancePaid": 0},
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_no = resp.data["order"]["orderNumber"]
        self.assertRegex(order_no, r"^[A-Z0-9]+-ORD-\d{3}$")
        self.assertLessEqual(len(order_no), 12)
