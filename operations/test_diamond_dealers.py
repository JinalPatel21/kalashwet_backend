"""Diamond dealers added in Party Ledgers are the suppliers for diamond purchases."""
from decimal import Decimal

from django.test import TestCase

from core.models import ERPRole
from core.test_high_priority import erp_client
from inventory.models import DiamondLot
from karigar.models import PartyAccount
from operations.models import Supplier


class DiamondDealerTests(TestCase):
    def setUp(self):
        self.client = erp_client()
        role = ERPRole.objects.get()
        role.permissions = {**role.permissions, "OPERATIONS": {"view": True, "manage": True}}
        role.save()

    def test_dealer_party_becomes_diamond_supplier(self):
        res = self.client.post("/v1/karigars/", {"name": "Mehul Shah", "firmName": "Shah Gems",
                                                 "partyType": "DIAMOND_SUPPLIER", "phone": "9876543210"}, format="json")
        self.assertIn(res.status_code, (200, 201), res.data)
        supplier = Supplier.objects.get()
        self.assertEqual((supplier.name, supplier.supplier_type, supplier.phone), ("Shah Gems", "DIAMOND", "9876543210"))
        # Karigars are not suppliers.
        PartyAccount.objects.create(name="Ravi", party_type="KARIGAR")
        self.assertEqual(Supplier.objects.count(), 1)
        # Edit and delete follow the party.
        party = PartyAccount.objects.get(name="Mehul Shah")
        party.phone = "9000000000"
        party.save()
        supplier.refresh_from_db()
        self.assertEqual(supplier.phone, "9000000000")
        party.is_active = False
        party.save(update_fields=["is_active", "updated_at"])
        supplier.refresh_from_db()
        self.assertFalse(supplier.is_active)

    def test_existing_same_name_supplier_is_linked_not_duplicated(self):
        Supplier.objects.create(name="Shah Gems", supplier_type="GOLD_BULLION")
        PartyAccount.objects.create(name="Mehul", firm_name="Shah Gems", party_type="DIAMOND_SUPPLIER")
        self.assertEqual(Supplier.objects.count(), 1)
        self.assertEqual(Supplier.objects.get().supplier_type, "DIAMOND")

    def test_diamond_purchase_creates_full_lot(self):
        party = PartyAccount.objects.create(name="Mehul", firm_name="Shah Gems", party_type="DIAMOND_SUPPLIER")
        supplier = Supplier.objects.get(extra__partyId=str(party.pk))
        res = self.client.post("/v1/operations/purchases/receive", {
            "supplierId": str(supplier.pk), "supplierInvoiceNumber": "SG-101", "date": "2026-12-05",
            "subtotal": 100000, "taxAmount": 1500, "total": 101500, "paidAmount": 0, "paymentMode": "Unpaid",
            "lines": [{"category": "diamonds", "item": {
                "lotNumber": "", "classification": "CVD", "shape": "Round", "sieveSize": "1.00 mm",
                "color": "F", "clarity": "VS1", "totalCarats": 5, "pieces": 100, "ratePerCarat": 20000,
            }}],
        }, format="json")
        self.assertIn(res.status_code, (200, 201), res.data)
        lot = DiamondLot.objects.get()
        self.assertEqual((lot.classification, lot.sieve_size, lot.color, lot.clarity), ("CVD", "1.00 mm", "F", "VS1"))
        self.assertEqual((lot.available_carats, lot.available_pieces, lot.rate_per_carat),
                         (Decimal("5.000"), 100, Decimal("20000.00")))
        self.assertEqual((lot.supplier_name, lot.voucher_number), ("Shah Gems", "SG-101"))
        supplier.refresh_from_db()
        self.assertEqual(supplier.balance_due, Decimal("101500.00"))


class StockScreenPurchaseTests(TestCase):
    """Showroom Stock & Vault sends new bullion / diamond stock through the
    same purchase receive as the purchasing desk."""

    def test_bullion_and_diamond_purchase_raise_supplier_dues(self):
        from decimal import Decimal
        from operations.models import Supplier, PurchaseReceipt
        from inventory.models import BullionStock, DiamondLot

        client = erp_client()
        role = ERPRole.objects.get()
        role.permissions = {**role.permissions, "OPERATIONS": {"view": True, "manage": True}}
        role.save()
        gold = Supplier.objects.create(name="Gold House", supplier_type="GOLD_BULLION")
        dealer = Supplier.objects.create(name="Gem Dealer", supplier_type="DIAMOND")
        res = client.post("/v1/operations/purchases/receive", {
            "supplierId": str(gold.pk), "supplierInvoiceNumber": "G-1", "date": "2026-12-05",
            "subtotal": 130000, "taxAmount": 3900, "total": 133900, "paidAmount": 33900, "paymentMode": "Bank Transfer",
            "lines": [{"category": "bullion", "item": {"batchNumber": "GB-T1", "metalType": "24K Bar", "purityPercentage": 99.9,
                                                       "weightGrams": 10, "ratePerGram": 13000, "location": "Safe", "notes": ""}}],
        }, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        res = client.post("/v1/operations/purchases/receive", {
            "supplierId": str(dealer.pk), "supplierInvoiceNumber": "D-1", "date": "2026-12-05",
            "subtotal": 30000, "taxAmount": 0, "total": 30000, "paidAmount": 0, "paymentMode": "Unpaid",
            "lines": [{"category": "diamonds", "item": {"lotNumber": "LOT-T1", "classification": "CVD", "shape": "Round",
                                                        "totalCarats": 2, "availableCarats": 2, "pieces": 40,
                                                        "ratePerCarat": 15000, "location": "Gem Vault Drawer"}}],
        }, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        gold.refresh_from_db(); dealer.refresh_from_db()
        self.assertEqual(gold.balance_due, Decimal("100000"))
        self.assertEqual(dealer.balance_due, Decimal("30000"))
        self.assertEqual(BullionStock.objects.get(batch_number="GB-T1").supplier_name, "Gold House")
        lot = DiamondLot.objects.get(lot_number="LOT-T1")
        self.assertEqual((lot.total_pieces, lot.supplier_name, lot.voucher_number), (40, "Gem Dealer", "D-1"))
        self.assertEqual(PurchaseReceipt.objects.count(), 2)

    def test_jewellery_purchase_keeps_item_details(self):
        from operations.models import Supplier
        from inventory.models import JewelleryStock

        client = erp_client()
        role = ERPRole.objects.get()
        role.permissions = {**role.permissions, "OPERATIONS": {"view": True, "manage": True}}
        role.save()
        sup = Supplier.objects.create(name="Ready Jewels", supplier_type="JEWELLERY")
        res = client.post("/v1/operations/purchases/receive", {
            "supplierId": str(sup.pk), "supplierInvoiceNumber": "J-9", "date": "2026-12-05",
            "subtotal": 50000, "taxAmount": 1500, "total": 51500, "paidAmount": 0, "paymentMode": "Unpaid",
            "lines": [{"category": "jewellery", "item": {
                "sku": "KW-R1", "tagNumber": "T1", "title": "Ring", "jewelleryCategory": "Rings", "goldPurity": "18K",
                "grossWeightGrams": 3.2, "netWeightGrams": 3, "diamondCarats": 0.4, "diamondPieces": 12,
                "costPrice": 50000, "sellingPrice": 65000, "hallmarkNumber": "AB1234", "image": "https://x/y.jpg",
                "goldRatePerGram": 10000, "notes": "Bought ready", "location": "Display Counter A"}}],
        }, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        piece = JewelleryStock.objects.get(sku="KW-R1")
        self.assertEqual((piece.category, piece.hallmark_number, piece.status), ("Rings", "AB1234", "IN_STOCK"))
        self.assertEqual(piece.extra.get("image"), "https://x/y.jpg")
        self.assertEqual(piece.extra.get("supplierName"), "Ready Jewels")
        sup.refresh_from_db()
        self.assertEqual(sup.balance_due, Decimal("51500"))

    def test_purchase_shows_in_dealer_passbook(self):
        from karigar.models import PartyLedgerEntry
        from karigar.services.parties import balance_for_party
        from accounting.services.rozmel import build_rozmel_summary

        client = erp_client()
        role = ERPRole.objects.get()
        role.permissions = {**role.permissions, "OPERATIONS": {"view": True, "manage": True}}
        role.save()
        party = PartyAccount.objects.create(name="sagar bhai", firm_name="323", party_type="DIAMOND_SUPPLIER")
        supplier = Supplier.objects.get(extra__partyId=str(party.pk))
        res = client.post("/v1/operations/purchases/receive", {
            "supplierId": str(supplier.pk), "supplierInvoiceNumber": "D-7", "date": "2026-12-05",
            "subtotal": 30000, "taxAmount": 75, "gstPercent": 0.25, "total": 30075, "paidAmount": 10000, "paymentMode": "Cash",
            "lines": [{"category": "diamonds", "item": {"lotNumber": "L7", "classification": "CVD", "shape": "Round",
                                                        "totalCarats": 2, "pieces": 40, "ratePerCarat": 15000}}],
        }, format="json")
        self.assertEqual(res.status_code, 201, res.content)
        bill = PartyLedgerEntry.objects.get(party=party, category="PURCHASE_BILL")
        self.assertIn("2.000 ct CVD Round (40 pcs) @ ₹15,000/ct", bill.description)
        self.assertIn("GST 0.25% ₹75.00", bill.description)
        bal = balance_for_party(party)
        self.assertEqual((bal["diaCts"], bal["diaPcs"], bal["cash"]), (2.0, 40, -20075.0))  # we owe ₹20,075
        # The bill is not cash; the ₹10,000 paid now is.
        day = build_rozmel_summary("2026-12-05")
        self.assertEqual([x["amount"] for x in day["javakList"]], [10000.0])
