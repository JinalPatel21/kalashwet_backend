from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from inventory.models import BullionStock, DiamondLot
from karigar.models import PartyAccount
from orders.models import ManufacturingOrder


class OrderHistoryAPITest(TestCase):
    def test_order_history_returns_batches_lots_and_karigar_vouchers(self):
        User = get_user_model()
        staff = User.objects.create_superuser(email="audit@example.com", name="Audit Admin", password="pw")
        client = APIClient()
        client.force_authenticate(user=staff)

        bullion = BullionStock.objects.create(
            batch_number="BULL-AUDIT-1",
            metal_type="24K Gold Bar",
            purity_percentage=Decimal("99.90"),
            weight_grams=Decimal("10.000"),
            fine_weight_grams=Decimal("9.990"),
            rate_per_gram=Decimal("13000.00"),
            supplier_name="Rajesh Bullion",
            status="IN_STOCK",
        )
        lot = DiamondLot.objects.create(
            lot_number="LOT-AUDIT-1",
            classification="Lab Grown CVD",
            shape="Round",
            sieve_size="1.50 mm",
            total_carats=Decimal("2.000"),
            available_carats=Decimal("2.000"),
            total_pieces=20,
            available_pieces=20,
            rate_per_carat=Decimal("15000.00"),
            status="IN_STOCK",
        )
        karigar = PartyAccount.objects.create(name="Ramesh Karigar", party_type="KARIGAR")
        order = ManufacturingOrder.objects.create(
            order_number="KS-ORD-AUDIT-1",
            order_date="2026-12-07",
            customer_name="Meera Shah",
            title="Solitaire Ring",
            purity="18K",
            total_amount=Decimal("65000.00"),
        )

        issue_res = client.post(
            f"/v1/manufacturing-orders/{order.pk}/issue-factory",
            {
                "karigarId": str(karigar.pk),
                "karigarName": karigar.name,
                "issuedGoldWeight": 3.0,
                "purity": "18K",
                "diamondItems": [
                    {
                        "lotId": str(lot.pk),
                        "lotNumber": lot.lot_number,
                        "shape": "Round",
                        "carats": 0.5,
                        "pieces": 5,
                        "ratePerCarat": 15000,
                    }
                ],
                "advanceCashPaid": 1000,
            },
            format="json",
        )
        self.assertEqual(issue_res.status_code, 200)

        ret_res = client.post(
            f"/v1/manufacturing-orders/{order.pk}/receive-factory",
            {
                "returnedGrossWeight": 3.0,
                "returnedGoldWeight": 2.75,
                "returnedScrapWeight": 0.15,
                "unusedGoldWeight": 0.05,
                "diamondCarats": 0.5,
                "goldMakingCharges": 1500,
                "diamondSettingCharges": 500,
                "hallmarkFee": 45,
            },
            format="json",
        )
        self.assertEqual(ret_res.status_code, 200)

        res = client.get(f"/v1/manufacturing-orders/{order.pk}/history")
        self.assertEqual(res.status_code, 200)
        payload = res.json()["data"]
        self.assertEqual(payload["order"]["orderNumber"], "KS-ORD-AUDIT-1")
        self.assertTrue(any(g["batchNumber"] == bullion.batch_number and g["supplier"] == "Rajesh Bullion" for g in payload["materialSources"]["gold"]))
        self.assertTrue(any(d["lotNumber"] == lot.lot_number for d in payload["materialSources"]["diamonds"]))
        self.assertGreaterEqual(len(payload["movements"]), 4)
        self.assertTrue(any(v["category"] == "GOLD_ISSUE" for v in payload["ledgerEntries"]))
        self.assertTrue(any(v["category"] == "GOLD_RETURN" for v in payload["ledgerEntries"]))

    def test_manual_bullion_batch_and_purity_conversion_and_diamond_supplier(self):
        User = get_user_model()
        staff = User.objects.create_superuser(email="batch@example.com", name="Batch Admin", password="pw")
        client = APIClient()
        client.force_authenticate(user=staff)

        oldest = BullionStock.objects.create(
            batch_number="BULL-OLD",
            metal_type="24K Bar Old",
            purity_percentage=Decimal("99.90"),
            weight_grams=Decimal("5.000"),
            fine_weight_grams=Decimal("4.995"),
            rate_per_gram=Decimal("13000.00"),
            supplier_name="Supplier Old",
            status="IN_STOCK",
        )
        chosen = BullionStock.objects.create(
            batch_number="BULL-CHOSEN",
            metal_type="24K Bar Chosen",
            purity_percentage=Decimal("99.90"),
            weight_grams=Decimal("10.000"),
            fine_weight_grams=Decimal("9.990"),
            rate_per_gram=Decimal("13000.00"),
            supplier_name="Supplier Chosen",
            status="IN_STOCK",
        )
        karigar = PartyAccount.objects.create(name="Kiran Setter", party_type="KARIGAR")
        order = ManufacturingOrder.objects.create(
            order_number="KS-ORD-CONV-1",
            order_date="2026-12-07",
            customer_name="Asha Patel",
            title="18K Ring",
            purity="18K",
            total_amount=Decimal("45000.00"),
        )

        # Issue 2.000g 18K (75%) from selected 24K (99.9%) batch with fine-gold conversion
        # Fine gold = 2.000 * 0.75 = 1.500g -> vault deduction = 1.500 * 100 / 99.9 = 1.502g
        issue_res = client.post(
            f"/v1/manufacturing-orders/{order.pk}/issue-factory",
            {
                "karigarId": str(karigar.pk),
                "karigarName": karigar.name,
                "issuedGoldWeight": 2.0,
                "purity": "18K",
                "bullionBatchId": str(chosen.pk),
                "purityConversionMode": "CONVERT_TO_BATCH",
                "diamondItems": [],
            },
            format="json",
        )
        self.assertEqual(issue_res.status_code, 200)
        oldest.refresh_from_db()
        chosen.refresh_from_db()
        self.assertEqual(oldest.weight_grams, Decimal("5.000"))
        self.assertEqual(chosen.weight_grams, Decimal("8.498"))

        # Returned un-lotted diamond helper and available_resources bullionBatches
        from inventory.services import available_resources, returned_diamond_lot
        res_avail = available_resources()
        self.assertTrue(any(b["batchNumber"] == "BULL-CHOSEN" for b in res_avail["bullionBatches"]))
        ret_lot = returned_diamond_lot(0.25, 3, source="Kiran Setter", reference_number=order.order_number)
        self.assertEqual(ret_lot.supplier_name, "Returned by Kiran Setter")
