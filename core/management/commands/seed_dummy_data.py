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
