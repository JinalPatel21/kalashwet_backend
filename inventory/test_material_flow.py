"""Gold & diamonds given to karigars come back into stock, and every piece
remembers which batches and lots it was made from."""
from decimal import Decimal

from django.test import TestCase

from core.test_high_priority import erp_client
from inventory.models import BullionStock, DiamondLot, JewelleryStock, StockMovement
from inventory.services import (
    SCRAP_STATUS, InsufficientStock, StockRuleError, issue_bullion, receive_bullion, refine_scrap,
)
from karigar.models import PartyAccount, PartyLedgerEntry
from orders.models import ManufacturingOrder

D = Decimal


class ScrapTests(TestCase):
    def setUp(self):
        BullionStock.objects.create(batch_number="G1", purity_percentage=D("75"), weight_grams=D("10"),
                                    fine_weight_grams=D("7.5"), rate_per_gram=D("5000"))

    def test_scrap_is_separate_and_never_issued(self):
        issue_bullion(D("10"), reference_number="JOB-1")
        scrap = receive_bullion(D("1.5"), scrap=True, source="Ravi", reference_number="JOB-1")
        self.assertEqual(scrap.status, SCRAP_STATUS)
        self.assertEqual(scrap.purity_percentage, D("75.00"))  # purity of the gold issued
        self.assertEqual(scrap.rate_per_gram, D("5000.00"))
        with self.assertRaises(InsufficientStock):
            issue_bullion(D("1"))

    def test_refine_scrap_records_loss_and_makes_usable_gold(self):
        issue_bullion(D("10"), reference_number="JOB-1")
        scrap = receive_bullion(D("2"), scrap=True, source="Ravi", reference_number="JOB-1")  # 1.5 g fine
        refined, loss = refine_scrap(scrap.pk, D("1.45"), D("99.9"))
        self.assertEqual(loss, D("0.051"))
        scrap.refresh_from_db()
        self.assertEqual((scrap.status, scrap.weight_grams), ("REFINED", D("0")))
        issue_bullion(D("1.4"))  # refined gold can now be issued
        with self.assertRaises(StockRuleError):
            refine_scrap(scrap.pk, D("1"), D("99.9"))  # already refined
        with self.assertRaises(StockRuleError):
            refine_scrap(receive_bullion(D("1"), scrap=True, source="x").pk, D("1.1"), D("100"))  # > fine in scrap

    def test_unused_gold_goes_back_as_usable(self):
        issue_bullion(D("10"), reference_number="JOB-1")
        back = receive_bullion(D("2"), scrap=False, source="Ravi", reference_number="JOB-1")
        self.assertEqual(back.status, "IN_STOCK")
        issue_bullion(D("2"))


class OrderMaterialFlowTests(TestCase):
    def setUp(self):
        self.client = erp_client()
        self.order = ManufacturingOrder.objects.create(order_number="KS-ORD-9", total_amount=90000)
        self.gold = BullionStock.objects.create(batch_number="G1", purity_percentage=D("75"), weight_grams=D("20"),
                                                fine_weight_grams=D("15"), rate_per_gram=D("5000"))
        self.lot = DiamondLot.objects.create(lot_number="L1", total_carats=D("5"), available_carats=D("5"),
                                             total_pieces=50, available_pieces=50, rate_per_carat=D("20000"),
                                             supplier_name="Surat Gems")

    def _act(self, action, body=None):
        return self.client.post(f"/v1/manufacturing-orders/{self.order.pk}/{action}", body or {}, format="json")

    def _issue(self, carats="1", lot=None):
        return self._act("issue-factory", {
            "issuedGoldWeight": 10, "karigarName": "Ravi",
            "diamondItems": [{"lotId": lot if lot is not None else str(self.lot.pk), "carats": carats, "pieces": 10}],
        })

    def test_diamonds_need_a_lot_and_enough_stock(self):
        self.assertEqual(self._issue(lot="").status_code, 400)
        self.assertEqual(self._issue(carats="9").status_code, 409)
        self.gold.refresh_from_db()
        self.assertEqual(self.gold.weight_grams, D("20"))  # whole step rolled back

    def test_full_cycle_returns_stock_and_traces_piece(self):
        self.assertEqual(self._issue().status_code, 200)
        self.lot.refresh_from_db()
        self.assertEqual((self.lot.available_carats, self.lot.available_pieces), (D("4"), 40))

        res = self._act("receive-factory", {
            "returnedGoldWeight": 8, "returnedScrapWeight": 1.2, "unusedGoldWeight": 0.6,
            "returnedDiamondCarats": 0.8,
            "unusedDiamonds": [{"lotId": str(self.lot.pk), "carats": 0.2, "pieces": 2}],
        })
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(BullionStock.objects.get(status=SCRAP_STATUS).weight_grams, D("1.2"))
        self.assertEqual(BullionStock.objects.get(entry_type="KARIGAR_RETURN").weight_grams, D("0.6"))
        self.lot.refresh_from_db()
        self.assertEqual(self.lot.available_carats, D("4.2"))
        ret = PartyLedgerEntry.objects.get(category="GOLD_RETURN")
        self.assertEqual(ret.gold_loss_grams, D("0.2"))

        self.assertEqual(self._act("inward-stock").status_code, 200)
        piece = JewelleryStock.objects.get()
        sources = piece.extra["materialSources"]
        self.assertEqual(sources["gold"][0]["batchNumber"], "G1")
        self.assertEqual(sources["diamonds"][0]["lotNumber"], "L1")
        self.assertEqual(sources["diamonds"][0]["carats"], 0.8)
        # gold: 10 g issued, 1.8 g back -> 8.2 g x 5000; diamonds 0.8 ct x 20000
        self.assertEqual(sources["materialCost"], 41000 + 16000)

    def test_returns_cannot_exceed_issue(self):
        self._issue()
        res = self._act("receive-factory", {"returnedGoldWeight": 9, "returnedScrapWeight": 3})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(BullionStock.objects.filter(status=SCRAP_STATUS).exists())


class KarigarDeskFlowTests(TestCase):
    def setUp(self):
        self.client = erp_client()
        self.party = PartyAccount.objects.create(name="Ravi", party_type="KARIGAR")
        BullionStock.objects.create(batch_number="G1", purity_percentage=D("75"), weight_grams=D("20"),
                                    fine_weight_grams=D("15"), rate_per_gram=D("5000"))
        self.lot = DiamondLot.objects.create(lot_number="L1", total_carats=D("5"), available_carats=D("5"))

    def _act(self, action, body):
        return self.client.post(f"/v1/karigars/{self.party.pk}/{action}", body, format="json")

    def test_issue_receive_and_balance(self):
        self.assertEqual(self._act("issue-gold", {"grossWeightGrams": 10, "jobCardNumber": "JC-1"}).status_code, 201)
        self.assertEqual(self._act("issue-diamonds", {"diamondCarats": 2, "lotId": "L1",
                                                      "jobCardNumber": "JC-1"}).status_code, 201)
        res = self._act("receive-gold", {"finishedWeightGrams": 7, "scrapWeightGrams": 1, "unusedWeightGrams": 1.5,
                                         "goldLossGrams": 0.5, "issuedWeightGrams": 10, "jobCardNumber": "JC-1"})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(BullionStock.objects.get(status=SCRAP_STATUS).weight_grams, D("1"))
        self.assertEqual(self._act("receive-diamonds", {"diamondCarats": 0.5, "lotId": "L1"}).status_code, 201)
        self.lot.refresh_from_db()
        self.assertEqual(self.lot.available_carats, D("3.5"))

        data = self.client.get("/v1/karigars/material-balance").data["data"]
        row = data["karigars"][0]
        self.assertEqual(row["gold"]["heldGrams"], 0.5)
        self.assertEqual(row["gold"]["lossPercent"], 5.0)
        self.assertTrue(row["lossAlert"])
        self.assertEqual(row["diamonds"]["heldCarats"], 1.5)

    def test_diamond_shortage_rolls_back(self):
        res = self._act("issue-diamonds", {"diamondCarats": 9, "lotId": "L1"})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(PartyLedgerEntry.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_diamonds_must_name_a_lot(self):
        self.assertEqual(self._act("issue-diamonds", {"diamondCarats": 1}).status_code, 400)

    def test_desk_payload_shapes(self):
        """The ERP desk sends `items` rows on issue and `carats`/`pieces` on receive."""
        lot2 = DiamondLot.objects.create(lot_number="L2", total_carats=D("3"), available_carats=D("3"))
        res = self._act("issue-diamonds", {"jobCardNumber": "JC-2", "items": [
            {"lotId": str(self.lot.pk), "carats": 1, "pieces": 4, "shape": "Round"},
            {"lotId": str(lot2.pk), "carats": 0.5, "pieces": 2, "shape": "Pear"},
        ]})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(PartyLedgerEntry.objects.filter(category="DIAMOND_ISSUE").count(), 2)
        lot2.refresh_from_db()
        self.assertEqual(lot2.available_carats, D("2.5"))
        # A shortage on the second row undoes the first.
        res = self._act("issue-diamonds", {"items": [{"lotId": "L1", "carats": 1}, {"lotId": "L2", "carats": 9}]})
        self.assertEqual(res.status_code, 400)
        self.lot.refresh_from_db()
        self.assertEqual(self.lot.available_carats, D("4"))
        # Returned with no lot chosen: becomes its own lot.
        res = self._act("receive-diamonds", {"carats": "0.3", "pieces": "3", "diamondShape": "Pear"})
        self.assertEqual(res.status_code, 201, res.data)
        returned = DiamondLot.objects.get(lot_number__startswith="RET-DIA")
        self.assertEqual((returned.available_carats, returned.supplier_name), (D("0.3"), "Returned by Ravi"))


class MiddlemanProfitTests(TestCase):
    """Gold stays the shop's; the factory charges labour. Profit = sale -
    (gold at purchase rate + diamonds at purchase rate + labour + hallmark)."""

    def setUp(self):
        self.client = erp_client()
        BullionStock.objects.create(batch_number="G13K", purity_percentage=D("99.9"), weight_grams=D("10"),
                                    fine_weight_grams=D("9.99"), rate_per_gram=D("13000"))
        self.lot = DiamondLot.objects.create(lot_number="LGD", total_carats=D("2"), available_carats=D("2"),
                                             rate_per_carat=D("15000"))
        self.order = ManufacturingOrder.objects.create(order_number="KS-ORD-MM", total_amount=40000)

    def _act(self, action, body=None):
        return self.client.post(f"/v1/manufacturing-orders/{self.order.pk}/{action}", body or {}, format="json")

    def test_profit_uses_purchase_rates_and_labour(self):
        from reports.services.dashboard import build_profit_loss

        self._act("issue-factory", {"issuedGoldWeight": 2, "karigarName": "Ravi",
                                    "diamondItems": [{"lotId": str(self.lot.pk), "carats": 0.5}]})
        self._act("receive-factory", {"returnedGoldWeight": 1.9, "returnedScrapWeight": 0.1,
                                      "returnedDiamondCarats": 0.5, "goldMakingCharges": 600,
                                      "diamondSettingCharges": 400, "hallmarkFee": 45})
        self.assertEqual(self._act("inward-stock").status_code, 200)
        # gold: 2 g issued, 0.1 g scrap back -> 1.9 g x 13,000 = 24,700; diamonds 0.5 x 15,000 = 7,500
        expected_cost = 24700 + 7500 + 600 + 400 + 45
        self.assertEqual(JewelleryStock.objects.get().cost_price, D(str(expected_cost)))
        row = next(r for r in build_profit_loss()["orderBreakdown"] if r["orderNumber"] == "KS-ORD-MM")
        self.assertEqual(row["directCost"], expected_cost)
        self.assertEqual(row["profit"], 40000 - expected_cost)
        self.assertEqual(row["costDetail"]["gold"], 24700)
        # A later purchase-rate correction flows straight into profit.
        BullionStock.objects.filter(batch_number="G13K").update(rate_per_gram=D("12000"))
        row = next(r for r in build_profit_loss()["orderBreakdown"] if r["orderNumber"] == "KS-ORD-MM")
        self.assertEqual(row["costDetail"]["gold"], 22800)


class ConvertedPurityReturnTests(TestCase):
    """24K bullion issued with Fine 24K Convert for an 18K order must book scrap &
    unused returns at 18K (75%) by default (or explicit purity override) instead of 24K."""

    def setUp(self):
        self.client = erp_client()
        self.batch = BullionStock.objects.create(
            batch_number="GB-999",
            metal_type="24K Fine Gold Bar (999.0)",
            purity_percentage=D("99.90"),
            weight_grams=D("3.000"),
            fine_weight_grams=D("2.997"),
            rate_per_gram=D("13300.00"),
        )
        self.order = ManufacturingOrder.objects.create(
            order_number="KS-ORD-18K-RET",
            purity="18K",
            total_amount=30000,
        )

    def _act(self, action, body=None):
        return self.client.post(f"/v1/manufacturing-orders/{self.order.pk}/{action}", body or {}, format="json")

    def test_convert_to_batch_returns_scrap_and_unused_at_order_purity(self):
        from inventory.services import material_sources

        # Issue 1.800g of 18K (75%) from 99.9% bullion -> 1.351g deducted (1.350g fine)
        iss = self._act("issue-factory", {
            "issuedGoldWeight": 1.8,
            "purity": "18K",
            "bullionBatchId": str(self.batch.pk),
            "purityConversionMode": "CONVERT_TO_BATCH",
            "karigarName": "Dixit",
        })
        self.assertEqual(iss.status_code, 200, iss.data)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.weight_grams, D("1.649"))

        # Receive 1.500g finished 18K + 0.200g 18K scrap + 0.100g 18K unused (0g loss)
        rec = self._act("receive-factory", {
            "returnedGoldWeight": 1.5,
            "returnedScrapWeight": 0.2,
            "unusedGoldWeight": 0.1,
        })
        self.assertEqual(rec.status_code, 200, rec.data)

        scrap = BullionStock.objects.get(status=SCRAP_STATUS)
        unused = BullionStock.objects.get(entry_type="KARIGAR_RETURN")
        self.assertEqual(scrap.purity_percentage, D("75.00"))
        self.assertEqual(scrap.fine_weight_grams, D("0.150"))
        self.assertEqual(unused.purity_percentage, D("75.00"))
        self.assertEqual(unused.fine_weight_grams, D("0.075"))
        # Proportional cost per gram: 13300 * 75 / 99.9 = 9984.98
        self.assertEqual(scrap.rate_per_gram, D("9984.98"))
        self.assertEqual(unused.rate_per_gram, D("9984.98"))

        # Costing uses fine gold net fraction: issued 1.351 * 99.9% = 1.349649g fine,
        # returned (0.2 + 0.1) * 75% = 0.225g fine -> ~83.33% retained
        sources = material_sources("KS-ORD-18K-RET")
        self.assertAlmostEqual(sources["goldCost"], 14975.87, delta=10.0)

    def test_explicit_unused_gold_purity_override_is_respected(self):
        self._act("issue-factory", {
            "issuedGoldWeight": 1.8,
            "purity": "18K",
            "bullionBatchId": str(self.batch.pk),
            "purityConversionMode": "CONVERT_TO_BATCH",
            "karigarName": "Dixit",
        })
        rec = self._act("receive-factory", {
            "returnedGoldWeight": 1.4,
            "returnedScrapWeight": 0.1,
            "scrapPurity": "18K",
            "unusedGoldWeight": 0.3,
            "unusedGoldPurity": "24K",
        })
        self.assertEqual(rec.status_code, 200, rec.data)
        scrap = BullionStock.objects.get(status=SCRAP_STATUS)
        unused = BullionStock.objects.get(entry_type="KARIGAR_RETURN")
        self.assertEqual(scrap.purity_percentage, D("75.00"))
        self.assertEqual(unused.purity_percentage, D("99.90"))
        self.assertEqual(unused.rate_per_gram, D("13300.00"))
