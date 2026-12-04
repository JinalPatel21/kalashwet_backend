from datetime import date, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from accounting.models import (
    BusinessLoan,
    Expense,
    OldGoldVoucher,
    PartnerConfig,
    PartnerTransaction,
)
from billing.models import Quotation, TaxInvoice
from catalog.models import Product, Variant
from core.models import ERPRole, ERPRoleAssignment, ERPSettings, LiveMetalRate
from core.services.access import MODULES
from designs.models import CustomDesignRequest, Design
from inventory.models import (
    BullionStock,
    DiamondLot,
    InventoryCountSession,
    JewelleryStock,
    StockMovement,
)
from karigar.models import PartyAccount, PartyLedgerEntry, UpadEntry
from operations.models import (
    ApprovalMemo,
    BankStatementLine,
    Branch,
    EInvoiceRecord,
    EWayBillRecord,
    HallmarkingJob,
    JournalEntry,
    LedgerAccount,
    PostedFinanceSource,
    PurchaseOrder,
    PurchaseReceipt,
    RepairJob,
    SalesReturn,
    StockTransfer,
    Supplier,
    SupplierPayment,
)
from orders.models import JobCard, ManufacturingOrder, Order
from payments.models import Payment
from pricing.models import Coupon, MetalRate, StoreShippingSettings
from user.models import Address, User

JOB_CARD_STAGES = [
    "CAD & 3D CAM Print",
    "Casting & Ghat Filing",
    "Diamond Setting",
    "Polishing & Rhodium",
    "Final QC & BIS Hallmarking",
]


class Command(BaseCommand):
    help = "Seeds realistic, idempotent dummy data across all Storefront and ERP APIs."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Clear previously seeded ERP dummy records before re-seeding.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        today = date.today().isoformat()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        next_week = (date.today() + timedelta(days=7)).isoformat()

        if options.get("reset"):
            self._reset_erp_tables()

        # 1. Storefront catalog & base rates
        self.stdout.write("Seeding storefront catalog and metal rates...")
        call_command("seed_data", stdout=self.stdout)
        MetalRate.objects.update_or_create(
            purity=MetalRate.Purity.P9K,
            defaults={"rate_per_gram": Decimal("4844.00")},
        )
        StoreShippingSettings.objects.update_or_create(
            key="default",
            defaults={"shipping_fee": Decimal("0.00")},
        )
        Coupon.objects.update_or_create(
            code="KALASH10",
            defaults={
                "discount_type": Coupon.DiscountType.PERCENTAGE,
                "value": Decimal("10.00"),
                "minimum_order": Decimal("15000.00"),
                "maximum_discount": Decimal("12000.00"),
                "is_active": True,
            },
        )
        Coupon.objects.update_or_create(
            code="WELCOME5000",
            defaults={
                "discount_type": Coupon.DiscountType.FIXED,
                "value": Decimal("5000.00"),
                "minimum_order": Decimal("40000.00"),
                "maximum_discount": Decimal("5000.00"),
                "is_active": True,
            },
        )

        # 2. Core settings, rates, roles & users (including Gold Purity & Diamond Master data)
        self.stdout.write("Seeding core settings, live rates, roles, and demo users...")
        sieve_presets = [
            {"id": "sv-080", "sieve": "0.80 mm", "mm": "0.80-0.89", "avgCt": "0.002", "label": "0.80 mm (0.80-0.89 mm)"},
            {"id": "sv-090", "sieve": "0.90 mm", "mm": "0.90-0.99", "avgCt": "0.003", "label": "0.90 mm (0.90-0.99 mm)"},
            {"id": "sv-100", "sieve": "1.00 mm", "mm": "1.00-1.09", "avgCt": "0.004", "label": "1.00 mm (1.00-1.09 mm)"},
            {"id": "sv-120", "sieve": "1.20 mm", "mm": "1.20-1.29", "avgCt": "0.006", "label": "1.20 mm (1.20-1.29 mm)"},
            {"id": "sv-140", "sieve": "1.40 mm", "mm": "1.40-1.49", "avgCt": "0.010", "label": "1.40 mm (1.40-1.49 mm)"},
            {"id": "sv-150", "sieve": "1.50 mm", "mm": "1.50-1.59", "avgCt": "0.012", "label": "1.50 mm (1.50-1.59 mm)"},
            {"id": "sv-160", "sieve": "1.60 mm", "mm": "1.60-1.69", "avgCt": "0.015", "label": "1.60 mm (1.60-1.69 mm)"},
            {"id": "sv-180", "sieve": "1.80 mm", "mm": "1.80-1.89", "avgCt": "0.021", "label": "1.80 mm (1.80-1.89 mm)"},
            {"id": "sv-200", "sieve": "2.00 mm", "mm": "2.00-2.09", "avgCt": "0.030", "label": "2.00 mm (2.00-2.09 mm)"},
            {"id": "sv-220", "sieve": "2.20 mm", "mm": "2.20-2.29", "avgCt": "0.039", "label": "2.20 mm (2.20-2.29 mm)"},
            {"id": "sv-240", "sieve": "2.40 mm", "mm": "2.40-2.49", "avgCt": "0.051", "label": "2.40 mm (2.40-2.49 mm)"},
            {"id": "sv-250", "sieve": "2.50 mm", "mm": "2.50-2.59", "avgCt": "0.058", "label": "2.50 mm (2.50-2.59 mm)"},
            {"id": "sv-270", "sieve": "2.70 mm", "mm": "2.70-2.79", "avgCt": "0.073", "label": "2.70 mm (2.70-2.79 mm)"},
            {"id": "sv-280", "sieve": "2.80 mm", "mm": "2.80-2.89", "avgCt": "0.081", "label": "2.80 mm (2.80-2.89 mm)"},
            {"id": "sv-300", "sieve": "3.00 mm", "mm": "3.00-3.09", "avgCt": "0.100", "label": "3.00 mm (3.00-3.09 mm)"},
            {"id": "sv-350", "sieve": "3.50 mm", "mm": "3.50-3.59", "avgCt": "0.159", "label": "3.50 mm (3.50-3.59 mm)"},
            {"id": "sv-400", "sieve": "4.00 mm", "mm": "4.00-4.09", "avgCt": "0.237", "label": "4.00 mm (4.00-4.09 mm)"},
            {"id": "sv-450", "sieve": "4.50 mm", "mm": "4.50-4.59", "avgCt": "0.337", "label": "4.50 mm (4.50-4.59 mm)"},
            {"id": "sv-500", "sieve": "5.00 mm", "mm": "5.00-5.09", "avgCt": "0.463", "label": "5.00 mm (5.00-5.09 mm)"},
            {"id": "sv-550", "sieve": "5.50 mm", "mm": "5.50-5.59", "avgCt": "0.615", "label": "5.50 mm (5.50-5.59 mm)"},
            {"id": "sv-600", "sieve": "6.00 mm", "mm": "6.00-6.09", "avgCt": "0.800", "label": "6.00 mm (6.00-6.09 mm)"},
        ]
        mm_diameter_presets = [
            "0.80", "0.90", "1.00", "1.10", "1.20", "1.30", "1.40", "1.50", "1.60", "1.70",
            "1.80", "1.90", "2.00", "2.10", "2.20", "2.30", "2.40", "2.50", "2.60", "2.70",
            "2.80", "2.90", "3.00", "3.25", "3.50", "3.75", "4.00", "4.25", "4.50", "4.75",
            "5.00", "5.50", "6.00", "6.50", "7.00", "7.50", "8.00", "9.00", "10.00",
        ]
        ERPSettings.objects.update_or_create(
            key="default",
            defaults={
                "gst_rate": Decimal("3.00"),
                "data": {
                    "company": {
                        "legalName": "Kalashwet Fine Jewellery Pvt. Ltd.",
                        "displayName": "Kalashwet",
                        "phone": "+91 98200 11223",
                        "email": "info@kalashwet.com",
                        "website": "https://kalashwet.com",
                        "address": "Zaveri Chambers, Varachha Diamond Hub",
                        "city": "Surat",
                        "state": "Gujarat",
                        "stateCode": "24",
                        "postalCode": "395006",
                        "country": "India",
                        "gstin": "24AABCK1234F1Z5",
                        "pan": "AABCK1234F",
                    },
                    "tax": {"gstRate": 3, "hsnCode": "7113"},
                    "pricing": {
                        "inventoryMakingRatePerGram": 500,
                        "invoiceMakingRatePerGram": 600,
                        "orderMakingRatePerGram": 600,
                        "quotationLabourRatePerGram": 500,
                        "quotationMeleeDiamondPerCarat": 15000,
                        "invoiceMeleeDiamondPerCarat": 15000,
                        "invoiceAccentStonePerCarat": 5000,
                    },
                    "jewellery": {
                        "categories": ["Rings", "Earrings", "Necklaces", "Bracelets", "Pendants", "Bangles", "Mangalsutra", "Chains", "Nose Pins"],
                    },
                    "metal": {
                        "purities": [
                            {"key": "24K", "label": "24 Karat Gold", "factor": 0.999, "purityPercentage": 99.9},
                            {"key": "22K", "label": "22 Karat Gold", "factor": 0.916, "purityPercentage": 91.6},
                            {"key": "18K", "label": "18 Karat Gold", "factor": 0.750, "purityPercentage": 75.0},
                            {"key": "14K", "label": "14 Karat Gold", "factor": 0.585, "purityPercentage": 58.5},
                            {"key": "10K", "label": "10 Karat Gold", "factor": 0.417, "purityPercentage": 41.7},
                            {"key": "9K", "label": "9 Karat Gold", "factor": 0.375, "purityPercentage": 37.5},
                        ],
                        "goldColors": ["Yellow Gold", "Rose Gold", "White Gold"],
                    },
                    "diamond": {
                        "classifications": ["Natural", "CVD", "HPHT", "Moissanite"],
                        "shapes": [
                            "Round", "Oval", "Pear", "Princess", "Heart", "Radiant", "Trillion", "Asscher", "Cushion",
                            "Marquise", "Emerald", "Baguette", "Rose Cut", "Kite", "Hexagon", "Trapezoid", "Bullet",
                            "Briolette", "Half Moon", "Old Mine Cut",
                        ],
                        "colors": list("DEFGHIJKLMNOPQRSTUVWXYZ"),
                        "clarities": ["FL", "IF", "VVS1", "VVS2", "VS1", "VS2", "SI1", "SI2", "I1", "I2", "I3"],
                        "sieves": sieve_presets,
                        "mmSizes": mm_diameter_presets,
                    },
                    "billing": {
                        "imagePresets": [
                            {"label": "Ring", "url": "/media/categories/ring.webp"},
                            {"label": "Earrings", "url": "/media/categories/earrings.webp"},
                            {"label": "Necklace", "url": "/media/categories/Necklaces.png"},
                            {"label": "Bracelet", "url": "/media/categories/bracelets.webp"},
                            {"label": "Bangle", "url": "/media/categories/bangles.webp"},
                            {"label": "Pendant", "url": "/media/categories/pendant.webp"},
                        ]
                    },
                },
            },
        )
        LiveMetalRate.objects.update_or_create(
            key="default",
            defaults={
                "gold_24k": Decimal("12916.00"),
                "gold_22k": Decimal("11831.00"),
                "gold_18k": Decimal("9687.00"),
                "gold_14k": Decimal("7556.00"),
                "gold_10k": Decimal("5386.00"),
                "extra_rates": {"gold9k": 4844},
                "silver": Decimal("155.70"),
                "moissanite_per_carat": Decimal("4500.00"),
                "lab_grown_per_carat": Decimal("15000.00"),
                "natural_diamond_per_carat": Decimal("72000.00"),
                "source": "seed",
            },
        )

        full_perms = {key: {"view": True, "manage": True} for key, _ in MODULES}
        billing_perms = {
            key: {"view": key in {"OVERVIEW", "BILLING", "QUOTATION", "INVENTORY", "RATES"}, "manage": key in {"BILLING", "QUOTATION"}}
            for key, _ in MODULES
        }
        workshop_role, _ = ERPRole.objects.update_or_create(
            key="workshop-manager",
            defaults={"name": "Workshop Manager", "rank": 50, "permissions": full_perms},
        )
        cashier_role, _ = ERPRole.objects.update_or_create(
            key="billing-cashier",
            defaults={"name": "Showroom Billing Desk", "rank": 10, "permissions": billing_perms},
        )

        customer, created = User.objects.get_or_create(
            email="customer@kalashwet.com",
            defaults={"name": "Meera Mehta", "phone": "+919876543210", "is_active": True},
        )
        if created:
            customer.set_password("Kalashwet@Customer123")
            customer.save(update_fields=["password"])

        manager, created = User.objects.get_or_create(
            email="manager@kalashwet.com",
            defaults={"name": "Rohan Shah", "is_staff": True, "is_active": True},
        )
        if created:
            manager.set_password("Kalashwet@Staff123")
            manager.save(update_fields=["password"])
        ERPRoleAssignment.objects.update_or_create(
            email=manager.email.lower(),
            defaults={"role": workshop_role},
        )

        billing_staff, created = User.objects.get_or_create(
            email="billing@kalashwet.com",
            defaults={"name": "Priya Patel", "is_staff": True, "is_active": True},
        )
        if created:
            billing_staff.set_password("Kalashwet@Staff123")
            billing_staff.save(update_fields=["password"])
        ERPRoleAssignment.objects.update_or_create(
            email=billing_staff.email.lower(),
            defaults={"role": cashier_role},
        )

        Address.objects.get_or_create(
            user=customer,
            pincode="400002",
            defaults={
                "full_name": "Meera Mehta",
                "phone": "+919876543210",
                "line1": "204 Heritage Residency, Marine Lines",
                "city": "Mumbai",
                "state": "Maharashtra",
                "is_default": True,
            },
        )

        # Storefront online orders & payments
        first_product = Product.objects.first()
        first_variant = Variant.objects.first()
        web_order, _ = Order.objects.get_or_create(
            number="ORD-WEB-1001",
            defaults={
                "user": customer,
                "status": Order.Status.CONFIRMED,
                "source": Order.Source.ONLINE_STORE,
                "status_history": [{"status": "confirmed", "at": today}],
                "items": [
                    {
                        "productId": first_product.pk if first_product else 1,
                        "variantId": first_variant.pk if first_variant else 1,
                        "name": first_product.name if first_product else "Mira Solitaire Diamond Ring",
                        "sku": first_variant.sku if first_variant else "KW-MIRA-18K-10",
                        "quantity": 1,
                        "price": 68500,
                    }
                ],
                "subtotal": Decimal("68500.00"),
                "discount": Decimal("3500.00"),
                "coupon_code": "KALASH10",
                "shipping": Decimal("0.00"),
                "total": Decimal("65000.00"),
                "shipping_address": {"full_name": "Meera Mehta", "city": "Mumbai", "pincode": "400002"},
                "payment_method": "razorpay",
                "razorpay_order_id": "order_demo_1001",
                "razorpay_payment_id": "pay_demo_1001",
            },
        )
        Payment.objects.get_or_create(
            order=web_order,
            provider_payment_id="pay_demo_1001",
            defaults={
                "provider": "razorpay",
                "provider_order_id": "order_demo_1001",
                "status": "captured",
                "amount": Decimal("65000.00"),
                "raw_response": {"method": "upi", "verified": True},
            },
        )

        # 3. Designs & Custom Design Requests
        self.stdout.write("Seeding designs and bespoke requests...")
        Design.objects.update_or_create(
            design_number="KS-RN-101",
            defaults={
                "title": "Aanya Oval Solitaire Ring",
                "category": "Rings",
                "description": "Cathedral basket solitaire ring crafted for 18K and 14K gold casting.",
                "image_url": "/media/categories/ring.webp",
                "files": {"images": ["/media/categories/ring.webp"]},
                "metal_variants": [
                    {"purity": "18K", "grossWeightGrams": 3.45, "netWeightGrams": 3.20},
                    {"purity": "14K", "grossWeightGrams": 3.10, "netWeightGrams": 2.85},
                ],
                "diamonds": [
                    {"stoneType": "CVD", "shape": "Oval", "pieces": 1, "carats": 1.05, "color": "E", "clarity": "VVS2"}
                ],
            },
        )
        Design.objects.update_or_create(
            design_number="KS-ER-204",
            defaults={
                "title": "Kavya Pave Halo Drop Earrings",
                "category": "Earrings",
                "description": "Daily-to-festive halo drops with screw-back South Indian locks.",
                "image_url": "/media/categories/earrings.webp",
                "files": {"images": ["/media/categories/earrings.webp"]},
                "metal_variants": [{"purity": "18K", "grossWeightGrams": 5.20, "netWeightGrams": 4.90}],
                "diamonds": [{"stoneType": "CVD", "shape": "Round", "pieces": 24, "carats": 0.72, "color": "F", "clarity": "VS1"}],
            },
        )
        Design.objects.update_or_create(
            design_number="KS-NK-309",
            defaults={
                "title": "Vivaah Emerald Riviera Necklace",
                "category": "Necklaces",
                "description": "Graduated tennis bridal necklace in 18K yellow gold.",
                "image_url": "/media/categories/Necklaces.png",
                "files": {"images": ["/media/categories/Necklaces.png"]},
                "metal_variants": [{"purity": "18K", "grossWeightGrams": 24.80, "netWeightGrams": 23.10}],
                "diamonds": [{"stoneType": "CVD", "shape": "Emerald", "pieces": 42, "carats": 8.40, "color": "D", "clarity": "VVS1"}],
            },
        )
        CustomDesignRequest.objects.get_or_create(
            customer_name="Ananya Desai",
            category="Rings",
            defaults={
                "customer_phone": "+919820112233",
                "customer_email": "ananya.desai@example.com",
                "metal_purity": "18K",
                "budget": Decimal("95000.00"),
                "notes": "Custom 1.5ct radiant cut bezel ring in 18K Rose Gold.",
                "status": "QUOTED",
            },
        )
        CustomDesignRequest.objects.get_or_create(
            customer_name="Vikramaditya Joshi",
            category="Bracelets",
            defaults={
                "customer_phone": "+919819556677",
                "customer_email": "vikram.j@example.com",
                "metal_purity": "22K",
                "budget": Decimal("185000.00"),
                "notes": "Mens 22K Kada bracelet 18g matte finish.",
                "status": "NEW",
            },
        )

        # 4. Inventory (Jewellery, Bullion, Diamonds, Movements, Audit Session)
        self.stdout.write("Seeding inventory vault (jewellery, bullion, diamonds)...")
        j1, _ = JewelleryStock.objects.update_or_create(
            sku="KS-STK-101",
            defaults={
                "tag_number": "TAG-101",
                "barcode": "890101000101",
                "title": "Aanya Oval Solitaire Ring (18K)",
                "category": "Rings",
                "gold_purity": "18K",
                "gross_weight_grams": Decimal("3.480"),
                "net_weight_grams": Decimal("3.220"),
                "diamond_carats": Decimal("1.050"),
                "diamond_pieces": 1,
                "cost_price": Decimal("52000.00"),
                "selling_price": Decimal("74500.00"),
                "hallmark_number": "HM-27101",
                "huid": "AB12CD",
                "location": "Main Safe Vault",
                "status": "IN_STOCK",
                "extra": {"image": "/media/categories/ring.webp"},
            },
        )
        j2, _ = JewelleryStock.objects.update_or_create(
            sku="KS-STK-102",
            defaults={
                "tag_number": "TAG-102",
                "barcode": "890101000102",
                "title": "Kavya Pave Halo Drop Earrings",
                "category": "Earrings",
                "gold_purity": "18K",
                "gross_weight_grams": Decimal("5.250"),
                "net_weight_grams": Decimal("4.950"),
                "diamond_carats": Decimal("0.720"),
                "diamond_pieces": 24,
                "cost_price": Decimal("64000.00"),
                "selling_price": Decimal("88000.00"),
                "hallmark_number": "HM-27102",
                "huid": "EF34GH",
                "location": "Main Safe Vault",
                "status": "IN_STOCK",
                "extra": {"image": "/media/categories/earrings.webp"},
            },
        )
        b1, _ = BullionStock.objects.update_or_create(
            batch_number="BULL-24K-01",
            defaults={
                "barcode": "890201000001",
                "metal_type": "24K Gold Bullion Bar",
                "purity_percentage": Decimal("99.90"),
                "weight_grams": Decimal("100.000"),
                "fine_weight_grams": Decimal("99.900"),
                "rate_per_gram": Decimal("12850.00"),
                "total_purchase_cost": Decimal("1285000.00"),
                "entry_type": "PURCHASE",
                "supplier_name": "Shree Zaveri Bullion",
                "voucher_number": "GRN-2026-001",
                "location": "Main Safe Vault",
                "status": "IN_STOCK",
            },
        )
        d1, _ = DiamondLot.objects.update_or_create(
            lot_number="DIA-CVD-01",
            defaults={
                "barcode": "890301000001",
                "classification": "CVD",
                "shape": "Round",
                "color": "E-F",
                "clarity": "VVS1-VVS2",
                "sieve_size": "+2.5 - 3.0",
                "total_carats": Decimal("25.000"),
                "available_carats": Decimal("23.230"),
                "total_pieces": 250,
                "available_pieces": 225,
                "rate_per_carat": Decimal("16500.00"),
                "location": "Diamond Safe",
                "status": "IN_STOCK",
            },
        )
        if not StockMovement.objects.exists():
            StockMovement.objects.create(
                category="jewellery",
                item_id=str(j1.pk),
                sku_or_lot=j1.sku,
                movement_type="INWARD",
                weight_delta=j1.net_weight_grams,
                carats_delta=j1.diamond_carats,
                reference_number="GRN-2026-001",
                note="Initial vault inward",
            )
            StockMovement.objects.create(
                category="bullion",
                item_id=str(b1.pk),
                sku_or_lot=b1.batch_number,
                movement_type="PURCHASE_INWARD",
                weight_delta=b1.weight_grams,
                reference_number="GRN-2026-001",
                note="100g 24K Bar received",
            )
        InventoryCountSession.objects.update_or_create(
            session_code="CNT-2026-001",
            defaults={
                "status": "completed",
                "counted_items": [j1.sku, j2.sku, b1.batch_number, d1.lot_number],
                "scans": [{"code": j1.barcode, "matched": True}, {"code": j2.barcode, "matched": True}],
            },
        )

        # 5. Karigar / Party Accounts, Ledgers & Upad
        self.stdout.write("Seeding parties, karigar ledgers, and upad...")
        karigar1, _ = PartyAccount.objects.update_or_create(
            name="Ramesh Sonar",
            defaults={
                "firm_name": "Ramesh Fine Casting & Setting",
                "party_type": PartyAccount.PartyType.KARIGAR,
                "phone": "+919821100200",
                "city": "Mumbai",
                "making_rate_per_gram": Decimal("650.00"),
                "setting_rate_per_stone": Decimal("120.00"),
                "gold_purities": ["18K", "22K"],
            },
        )
        cust_party, _ = PartyAccount.objects.update_or_create(
            name="Meera Mehta",
            defaults={
                "party_type": PartyAccount.PartyType.CUSTOMER,
                "phone": "+919876543210",
                "city": "Mumbai",
            },
        )
        PartyLedgerEntry.objects.update_or_create(
            voucher_no="KAR-ISS-001",
            defaults={
                "party": karigar1,
                "party_name": karigar1.name,
                "party_type": karigar1.party_type,
                "entry_date": yesterday,
                "category": "GOLD_ISSUE",
                "transaction_type": PartyLedgerEntry.TxType.DEBIT,
                "gold_weight_grams": Decimal("6.000"),
                "gold_purity": "18K",
                "job_card_number": "JC-2026-01",
                "design_number": "KS-RN-101",
                "description": "Issued 18K casting metal for Job Card JC-2026-01",
            },
        )
        PartyLedgerEntry.objects.update_or_create(
            voucher_no="KAR-RET-001",
            defaults={
                "party": karigar1,
                "party_name": karigar1.name,
                "party_type": karigar1.party_type,
                "entry_date": today,
                "category": "GOLD_RETURN",
                "transaction_type": PartyLedgerEntry.TxType.CREDIT,
                "gold_weight_grams": Decimal("5.850"),
                "finished_weight_grams": Decimal("3.450"),
                "scrap_weight_grams": Decimal("2.400"),
                "gold_loss_grams": Decimal("0.150"),
                "making_gold_grams": Decimal("3.450"),
                "making_rate_per_gram": Decimal("650.00"),
                "making_amount": Decimal("2242.50"),
                "amount": Decimal("2242.50"),
                "job_card_number": "JC-2026-01",
                "description": "Finished piece + scrap returned with standard loss",
            },
        )
        PartyLedgerEntry.objects.update_or_create(
            voucher_no="CUST-REC-001",
            defaults={
                "party": cust_party,
                "party_name": cust_party.name,
                "party_type": cust_party.party_type,
                "entry_date": today,
                "category": "CUSTOMER_RECEIPT",
                "transaction_type": PartyLedgerEntry.TxType.CREDIT,
                "amount": Decimal("76735.00"),
                "payment_mode": "UPI",
                "order_id": "KS-ORD-2026-01",
                "description": "Full payment received for INV-2026-001",
            },
        )
        UpadEntry.objects.update_or_create(
            voucher_no="UPAD-2026-01",
            defaults={
                "person_name": "Ramesh Sonar",
                "person_type": "KARIGAR",
                "upad_type": "STAFF_ADVANCE",
                "entry_date": yesterday,
                "amount": Decimal("5000.00"),
                "payment_mode": "Cash",
                "purpose": "Workshop advance",
                "status": "ACTIVE",
            },
        )

        # 6. ERP Manufacturing Orders & Job Cards
        self.stdout.write("Seeding manufacturing orders and job cards...")
        ord1, _ = ManufacturingOrder.objects.update_or_create(
            order_number="KS-ORD-2026-01",
            defaults={
                "status": "READY",
                "order_date": yesterday,
                "customer_name": "Meera Mehta",
                "customer_phone": "+919876543210",
                "customer_email": "customer@kalashwet.com",
                "design_number": "KS-RN-101",
                "title": "Aanya Oval Solitaire Ring",
                "purity": "18K",
                "subtotal": Decimal("74500.00"),
                "discount": Decimal("0.00"),
                "total_amount": Decimal("76735.00"),
                "paid_amount": Decimal("76735.00"),
                "balance_due": Decimal("0.00"),
                "cost_amount": Decimal("52000.00"),
                "items": [{"designNumber": "KS-RN-101", "title": "Aanya Oval Solitaire Ring", "purity": "18K", "qty": 1, "amount": 74500}],
                "payments": [{"amount": 76735, "mode": "UPI", "date": today}],
            },
        )
        ord2, _ = ManufacturingOrder.objects.update_or_create(
            order_number="KS-ORD-2026-02",
            defaults={
                "status": "IN_PRODUCTION",
                "order_date": today,
                "customer_name": "Ananya Desai",
                "customer_phone": "+919820112233",
                "customer_email": "ananya.desai@example.com",
                "design_number": "KS-ER-204",
                "title": "Kavya Pave Halo Drop Earrings",
                "purity": "18K",
                "subtotal": Decimal("85436.89"),
                "discount": Decimal("0.00"),
                "total_amount": Decimal("88000.00"),
                "paid_amount": Decimal("35000.00"),
                "balance_due": Decimal("53000.00"),
                "cost_amount": Decimal("64000.00"),
                "items": [{"designNumber": "KS-ER-204", "title": "Kavya Pave Halo Drop Earrings", "purity": "18K", "qty": 1, "amount": 85436.89}],
                "payments": [{"amount": 35000, "mode": "Bank Transfer", "date": today}],
            },
        )
        JobCard.objects.update_or_create(
            job_card_number="JC-2026-01",
            defaults={
                "order": ord1,
                "order_number": ord1.order_number,
                "status": "COMPLETED",
                "current_stage_index": 4,
                "issued_at": yesterday,
                "stages": [
                    {"name": s, "status": "COMPLETED", "karigarName": karigar1.name}
                    for s in JOB_CARD_STAGES
                ],
            },
        )
        JobCard.objects.update_or_create(
            job_card_number="JC-2026-02",
            defaults={
                "order": ord2,
                "order_number": ord2.order_number,
                "status": "IN_PRODUCTION",
                "current_stage_index": 2,
                "issued_at": today,
                "stages": [
                    {
                        "name": s,
                        "status": "COMPLETED" if idx < 2 else ("IN_PROGRESS" if idx == 2 else "PENDING"),
                        "karigarName": karigar1.name,
                    }
                    for idx, s in enumerate(JOB_CARD_STAGES)
                ],
            },
        )

        # 7. Billing (Tax Invoices & Quotations)
        self.stdout.write("Seeding billing invoices and quotations...")
        inv1, _ = TaxInvoice.objects.update_or_create(
            invoice_number="INV-2026-001",
            defaults={
                "order": ord1,
                "order_number": ord1.order_number,
                "customer_name": "Meera Mehta",
                "customer_phone": "+919876543210",
                "customer_gstin": "27AAACM9999K1Z2",
                "invoice_date": today,
                "subtotal": Decimal("74500.00"),
                "taxable_amount": Decimal("74500.00"),
                "gst_rate": Decimal("3.00"),
                "gst_amount": Decimal("2235.00"),
                "total_amount": Decimal("76735.00"),
                "paid_amount": Decimal("76735.00"),
                "refunded_amount": Decimal("0.00"),
                "status": "PAID",
                "payment_status": "PAID",
                "items": [
                    {
                        "id": "item-1",
                        "designNumber": "KS-RN-101",
                        "sku": "KW-KSRN101-001",
                        "description": "Aanya Oval Solitaire Ring",
                        "category": "Rings",
                        "metalColor": "Yellow Gold",
                        "ringSize": "12",
                        "hsnCode": "7113",
                        "goldPurity": "18K",
                        "grossWeightGrams": 3.480,
                        "netWeightGrams": 3.220,
                        "goldRatePerGram": 9687,
                        "goldValue": 31192,
                        "diamondCarats": 1.050,
                        "diamondPieces": 1,
                        "diamondRatePerCarat": 39500,
                        "diamondValue": 41475,
                        "diamondBreakdown": [{"shape": "Oval", "code": "OVL VVS2 E", "size": "Solitaire", "pieces": 1, "carats": 1.05, "rate": 39500, "amount": 41475}],
                        "makingRatePerGram": 570,
                        "makingCharges": 1833,
                        "qty": 1,
                        "totalAmount": 74500,
                    }
                ],
                "payments": [{"amount": 76735, "mode": "UPI", "date": today}],
            },
        )
        Quotation.objects.update_or_create(
            quotation_number="QT-2026-001",
            defaults={
                "customer_name": "Vikramaditya Joshi",
                "customer_phone": "+919819556677",
                "quotation_date": today,
                "status": "SENT",
                "subtotal": Decimal("179611.65"),
                "gst_rate": Decimal("3.00"),
                "gst_amount": Decimal("5388.35"),
                "total_amount": Decimal("185000.00"),
                "items": [{"title": "Custom 22K Gold Kada (18g)", "qty": 1, "amount": 179611.65}],
            },
        )

        # 8. Accounting (Expenses, Loans, Old Gold, Partners)
        self.stdout.write("Seeding expenses, loans, old gold, and partners...")
        Expense.objects.get_or_create(
            title="Showroom Monthly Rent",
            expense_date=date.today(),
            defaults={"category": "Rent", "amount": Decimal("45000.00"), "payment_mode": "Bank Transfer", "paid_to": "Zaveri Estates"},
        )
        Expense.objects.get_or_create(
            title="Luxury Velvet Jewellery Boxes",
            expense_date=date.today(),
            defaults={"category": "Packaging", "amount": Decimal("8500.00"), "payment_mode": "UPI", "paid_to": "Royal Packagers"},
        )
        BusinessLoan.objects.get_or_create(
            bank_or_lender="HDFC Bank Business Capital",
            loan_type="Working Capital Loan",
            defaults={
                "total_principal": Decimal("1000000.00"),
                "interest_rate_percent": Decimal("10.50"),
                "tenure_months": 24,
                "monthly_emi_amount": Decimal("46376.00"),
                "emis_paid_count": 4,
                "remaining_emis": 20,
                "outstanding_principal": Decimal("850000.00"),
                "next_due_date": next_week,
                "status": "ACTIVE",
            },
        )
        OldGoldVoucher.objects.update_or_create(
            voucher_number="OGV-2026-001",
            defaults={
                "voucher_date": yesterday,
                "customer_name": "Meera Mehta",
                "customer_phone": "+919876543210",
                "items": [
                    {"description": "Old 22K Bangle", "grossWeightGrams": 12.0, "dustStoneDeductionGrams": 0.4, "netWeightGrams": 11.6, "purityPercent": 91.6, "fineGoldGrams": 10.626, "ratePerGram": 12916, "totalAmount": 137245}
                ],
                "total_gross_weight": Decimal("12.000"),
                "total_net_weight": Decimal("11.600"),
                "total_fine_gold": Decimal("10.626"),
                "total_valuation_amount": Decimal("137245.00"),
                "settlement_type": "CASH_PAYOUT",
                "stock_disposition": "ADD_TO_BULLION_VAULT",
                "payment_mode": "Bank Transfer",
            },
        )
        PartnerConfig.objects.update_or_create(
            partner_key="partner1",
            defaults={"partner_id": "p1", "name": "Aarav Kalashwet"},
        )
        PartnerConfig.objects.update_or_create(
            partner_key="partner2",
            defaults={"partner_id": "p2", "name": "Devansh Kalashwet"},
        )
        PartnerTransaction.objects.get_or_create(
            partner_id="p1",
            tx_date=today,
            tx_type="COLLECTION",
            defaults={
                "partner_name": "Aarav Kalashwet",
                "amount": Decimal("50000.00"),
                "status": "HELD",
                "description": "Showroom counter settlement held by partner",
            },
        )

        # 9. Operations & General Ledger
        self.stdout.write("Seeding operations, suppliers, purchases, and general ledger...")
        Branch.objects.update_or_create(
            code="MUM-HQ",
            defaults={"name": "Mumbai Zaveri Flagship", "branch_type": "SHOWROOM", "city": "Mumbai", "gstin": "27AABCK1234F1Z5"},
        )
        Branch.objects.update_or_create(
            code="SUR-BR",
            defaults={"name": "Surat Diamond Unit", "branch_type": "WORKSHOP", "city": "Surat", "gstin": "24AABCK1234F1Z1"},
        )
        sup1, _ = Supplier.objects.update_or_create(
            name="Shree Zaveri Bullion",
            defaults={
                "supplier_type": "GOLD_BULLION",
                "phone": "+919820099887",
                "address": "Mumbai",
                "balance_due": Decimal("185000.00"),
            },
        )
        po1, _ = PurchaseOrder.objects.update_or_create(
            po_number="PO-2026-001",
            defaults={
                "supplier": sup1,
                "supplier_name": sup1.name,
                "category": "BULLION",
                "order_date": yesterday,
                "expected_date": today,
                "total_amount": Decimal("1285000.00"),
                "status": "RECEIVED",
                "items": [{"description": "100g 24K Bullion Bar", "weightGrams": 100, "amount": 1285000}],
            },
        )
        pur1, _ = PurchaseReceipt.objects.update_or_create(
            receipt_number="GRN-2026-001",
            defaults={
                "purchase_order": po1,
                "supplier": sup1,
                "supplier_name": sup1.name,
                "category": "bullion",
                "receipt_date": yesterday,
                "total_amount": Decimal("1285000.00"),
                "paid_amount": Decimal("1100000.00"),
                "payment_mode": "RTGS",
                "items": [{"metalType": "24K Gold Bullion", "weightGrams": 100, "totalCost": 1285000}],
            },
        )
        SupplierPayment.objects.get_or_create(
            voucher_no="SUPP-2026-001",
            defaults={
                "supplier": sup1,
                "supplier_name": sup1.name,
                "amount": Decimal("100000.00"),
                "payment_date": today,
                "payment_mode": "RTGS",
                "reference_number": "UTR9823412001",
            },
        )
        RepairJob.objects.update_or_create(
            repair_number="REP-2026-001",
            defaults={
                "customer_name": "Meera Mehta",
                "customer_phone": "+919876543210",
                "item_description": "18K Ring Rhodium Polish & Prong Tighten",
                "received_weight_grams": Decimal("3.200"),
                "estimated_cost": Decimal("1200.00"),
                "status": "IN_PROGRESS",
                "received_date": today,
                "due_date": next_week,
            },
        )
        StockTransfer.objects.update_or_create(
            transfer_number="TRF-2026-001",
            defaults={
                "from_branch": "Surat Diamond Unit",
                "to_branch": "Mumbai Zaveri Flagship",
                "category": "jewellery",
                "item_id": str(j2.pk),
                "item_label": j2.sku,
                "status": "RECEIVED",
                "transfer_date": yesterday,
                "received_at": today,
            },
        )
        ApprovalMemo.objects.update_or_create(
            memo_number="MEMO-2026-001",
            defaults={
                "customer_name": "Neha Kapoor",
                "customer_phone": "+919820445566",
                "category": "jewellery",
                "item_id": str(j2.pk),
                "item_label": j2.title,
                "issue_date": today,
                "due_date": next_week,
                "status": "OPEN",
            },
        )
        HallmarkingJob.objects.update_or_create(
            job_number="HMK-2026-001",
            defaults={
                "center_name": "Mumbai BIS Assaying & Hallmarking Centre",
                "category": "jewellery",
                "item_id": str(j1.pk),
                "item_label": j1.sku,
                "huid": "AB12CD",
                "hallmark_number": "HM-27101",
                "status": "COMPLETED",
                "sent_date": yesterday,
            },
        )
        SalesReturn.objects.update_or_create(
            return_number="RET-2026-001",
            defaults={
                "invoice": inv1,
                "invoice_number": inv1.invoice_number,
                "customer_name": inv1.customer_name,
                "return_date": today,
                "refund_amount": Decimal("0.00"),
                "qc_status": "PENDING_QC",
                "reason": "Ring size resize exchange request",
            },
        )
        EInvoiceRecord.objects.update_or_create(
            invoice=inv1,
            defaults={
                "invoice_number": inv1.invoice_number,
                "irn": "IRN-DEMO-2026-001",
                "ack_no": "ACK-2026-001",
                "ack_date": today,
                "status": "REGISTERED",
            },
        )
        EWayBillRecord.objects.update_or_create(
            ewb_number="EWB-2026-001",
            defaults={
                "invoice_number": inv1.invoice_number,
                "transporter_name": "Sequel Logistics",
                "vehicle_number": "MH-01-KW-7113",
                "from_place": "Mumbai",
                "to_place": "Pune",
                "distance_km": 150,
                "status": "GENERATED",
                "valid_upto": next_week,
            },
        )

        # Chart of accounts & GL journals
        accounts_seed = [
            ("1000", "Cash / Bank", "ASSET", Decimal("1500000.00")),
            ("1100", "Accounts Receivable", "ASSET", Decimal("53000.00")),
            ("1400", "Inventory Asset", "ASSET", Decimal("1401000.00")),
            ("2000", "Accounts Payable", "LIABILITY", Decimal("-185000.00")),
            ("4000", "Sales Revenue", "INCOME", Decimal("0.00")),
            ("5100", "Operating Expenses", "EXPENSE", Decimal("0.00")),
        ]
        for code, name, acc_type, opening in accounts_seed:
            LedgerAccount.objects.update_or_create(
                code=code,
                defaults={"name": name, "account_type": acc_type, "opening_balance": opening, "is_system": True},
            )

        jrn1, _ = JournalEntry.objects.update_or_create(
            entry_number="JRN-2026-001",
            defaults={
                "entry_date": today,
                "narration": f"Posted sales invoice {inv1.invoice_number} ({inv1.customer_name})",
                "source_kind": "invoice",
                "source_id": str(inv1.pk),
                "lines": [
                    {"accountCode": "1100", "accountName": "Accounts Receivable", "debit": 76735.0, "credit": 0.0},
                    {"accountCode": "4000", "accountName": "Sales Revenue", "debit": 0.0, "credit": 76735.0},
                ],
                "total_debit": Decimal("76735.00"),
                "total_credit": Decimal("76735.00"),
            },
        )
        PostedFinanceSource.objects.update_or_create(
            source_kind="invoice",
            source_id=str(inv1.pk),
            defaults={"journal_entry": jrn1},
        )
        BankStatementLine.objects.get_or_create(
            reference="UPI-76735-INV001",
            defaults={
                "statement_date": today,
                "bank_account": "HDFC Zaveri Current A/C",
                "description": "Meera Mehta Invoice Settlement",
                "debit": Decimal("0.00"),
                "credit": Decimal("76735.00"),
                "matched": True,
                "matched_source_kind": "invoice",
                "matched_source_id": str(inv1.pk),
            },
        )

        self.stdout.write(self.style.SUCCESS("Successfully seeded dummy data across all Storefront and ERP APIs!"))

    def _reset_erp_tables(self):
        for model in [
            PostedFinanceSource,
            BankStatementLine,
            JournalEntry,
            LedgerAccount,
            EWayBillRecord,
            EInvoiceRecord,
            SalesReturn,
            HallmarkingJob,
            ApprovalMemo,
            StockTransfer,
            RepairJob,
            SupplierPayment,
            PurchaseReceipt,
            PurchaseOrder,
            Supplier,
            Branch,
            PartnerTransaction,
            PartnerConfig,
            OldGoldVoucher,
            BusinessLoan,
            Expense,
            Quotation,
            TaxInvoice,
            JobCard,
            ManufacturingOrder,
            UpadEntry,
            PartyLedgerEntry,
            PartyAccount,
            InventoryCountSession,
            StockMovement,
            DiamondLot,
            BullionStock,
            JewelleryStock,
            CustomDesignRequest,
            Design,
            Payment,
            Order,
        ]:
            model.objects.all().delete()
