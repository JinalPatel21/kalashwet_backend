from copy import deepcopy
import re
from time import time
from django.db import transaction
from core.base import now_iso
from core.models import ERPRole, ERPRoleAssignment, ERPSettings


def merge(existing, updates):
    result = deepcopy(existing or {})
    for key, value in (updates or {}).items():
        result[key] = merge(result.get(key, {}), value) if isinstance(value, dict) else value
    return result


CREATABLE_LISTS = {
    ("access", "roles"),
    ("jewellery", "categories"),
    ("jewellery", "erpCategories"),
    ("metal", "purities"),
    ("metal", "goldColors"),
    ("metal", "silverColors"),
    ("diamond", "colors"),
    ("diamond", "clarities"),
    ("diamond", "shapes"),
    ("diamond", "classifications"),
    ("diamond", "sieves"),
    ("diamond", "mmSizes"),
    ("operations", "paymentModes"),
    ("operations", "bankAccounts"),
    ("operations", "expenseCategories"),
    ("operations", "courierPartners"),
    ("operations", "rozmelInwardCategories"),
    ("operations", "rozmelOutwardCategories"),
    ("billing", "stateOptions"),
    ("billing", "otherChargePresets"),
    ("oldGold", "idProofTypes"),
    ("inventory", "bullionTypes"),
    ("inventory", "locations"),
    ("inventory", "certificateLabs"),
    ("operations", "tdsSections"),
    ("operations", "insuranceTypes"),
    ("operations", "orderStages"),
    ("operations", "partyTypes"),
    ("crm", "b2bTiers"),
    ("crm", "notificationChannels"),
    ("crm", "attendanceStatuses"),
    ("inventory", "assortmentActions"),
    ("inventory", "workshopRecoveryTypes"),
    ("oldGold", "purityPresets"),
}


def _role_slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower()).strip("-")


def _master_roles_payload():
    return [
        {
            "id": role.key,
            "key": role.key,
            "name": role.name,
            "label": role.name,
            "rank": role.rank,
        }
        for role in ERPRole.objects.order_by("-rank", "name")
    ]


DEFAULT_INVENTORY_STATUS_OPTIONS = [
    {"id": "ALL", "label": "All stock statuses", "color": "bg-slate-100 text-slate-700 border-slate-200"},
    {"id": "AVAILABLE", "label": "Available (In Stock & Display)", "color": "bg-emerald-50 text-emerald-800 border-emerald-200"},
    {"id": "ON_DISPLAY", "label": "On Display", "color": "bg-emerald-50 text-emerald-800 border-emerald-200"},
    {"id": "IN_STOCK", "label": "In Vault", "color": "bg-blue-50 text-blue-800 border-blue-200"},
    {"id": "IN_VAULT", "label": "In Vault", "color": "bg-blue-50 text-blue-800 border-blue-200"},
    {"id": "RESERVED", "label": "Reserved", "color": "bg-amber-50 text-amber-800 border-amber-200"},
    {"id": "APPROVAL_MEMO", "label": "On Memo", "color": "bg-purple-50 text-purple-800 border-purple-200"},
    {"id": "ON_APPROVAL", "label": "On Memo", "color": "bg-purple-50 text-purple-800 border-purple-200"},
    {"id": "AT_HALLMARKING", "label": "At Hallmarking", "color": "bg-indigo-50 text-indigo-800 border-indigo-200"},
    {"id": "SOLD", "label": "Sold", "color": "bg-rose-600 text-white border-rose-700"},
    {"id": "QC_HOLD", "label": "Returned - QC check", "color": "bg-orange-50 text-orange-800 border-orange-200"},
    {"id": "IN_REPAIR", "label": "In Repair", "color": "bg-yellow-50 text-yellow-800 border-yellow-200"},
    {"id": "SCRAP", "label": "Scrap", "color": "bg-slate-200 text-slate-700 border-slate-300"},
]

DEFAULT_DIAMOND_SHAPES = [
    "Round", "Oval", "Pear", "Princess", "Heart", "Radiant", "Trillion",
    "Asscher", "Cushion", "Marquise", "Emerald", "Baguette", "Tapered Baguette",
    "Rose Cut", "Kite", "Hexagon", "Trapezoid", "Bullet", "Briolette", "Half Moon", "Old Mine Cut",
]

DEFAULT_DIAMOND_SIEVES = [
    # Exact workshop Round melee sieve ↔ MM chart (37 rows)
    {"id": "sv-rnd-m0000", "sieve": "-0000", "mm": "0.70", "avgCt": "", "shapes": ["Round"], "label": "-0000 (0.70)"},
    {"id": "sv-rnd-0000-000", "sieve": "+0000-000", "mm": "0.80", "avgCt": "", "shapes": ["Round"], "label": "+0000-000 (0.80)"},
    {"id": "sv-rnd-000-00", "sieve": "+000-00", "mm": "0.90", "avgCt": "", "shapes": ["Round"], "label": "+000-00 (0.90)"},
    {"id": "sv-rnd-00-0", "sieve": "+00-0", "mm": "1.00", "avgCt": "", "shapes": ["Round"], "label": "+00-0 (1.00)"},
    {"id": "sv-rnd-0-1", "sieve": "+0-1", "mm": "1.10", "avgCt": "", "shapes": ["Round"], "label": "+0-1 (1.10)"},
    {"id": "sv-rnd-1-1.5", "sieve": "+1-1.5", "mm": "1.15", "avgCt": "", "shapes": ["Round"], "label": "+1-1.5 (1.15)"},
    {"id": "sv-rnd-1.5-2", "sieve": "+1.5-2", "mm": "1.20", "avgCt": "", "shapes": ["Round"], "label": "+1.5-2 (1.20)"},
    {"id": "sv-rnd-2-2.5", "sieve": "+2-2.5", "mm": "1.25", "avgCt": "", "shapes": ["Round"], "label": "+2-2.5 (1.25)"},
    {"id": "sv-rnd-2.5-3", "sieve": "+2.5-3", "mm": "1.30", "avgCt": "", "shapes": ["Round"], "label": "+2.5-3 (1.30)"},
    {"id": "sv-rnd-3-3.5", "sieve": "+3-3.5", "mm": "1.35", "avgCt": "", "shapes": ["Round"], "label": "+3-3.5 (1.35)"},
    {"id": "sv-rnd-3.5-4", "sieve": "+3.5-4", "mm": "1.40", "avgCt": "", "shapes": ["Round"], "label": "+3.5-4 (1.40)"},
    {"id": "sv-rnd-4-4.5", "sieve": "+4-4.5", "mm": "1.45", "avgCt": "", "shapes": ["Round"], "label": "+4-4.5 (1.45)"},
    {"id": "sv-rnd-4.5-5", "sieve": "+4.5-5", "mm": "1.50", "avgCt": "", "shapes": ["Round"], "label": "+4.5-5 (1.50)"},
    {"id": "sv-rnd-5-5.5", "sieve": "+5-5.5", "mm": "1.55", "avgCt": "", "shapes": ["Round"], "label": "+5-5.5 (1.55)"},
    {"id": "sv-rnd-5.5-6", "sieve": "+5.5-6", "mm": "1.60", "avgCt": "", "shapes": ["Round"], "label": "+5.5-6 (1.60)"},
    {"id": "sv-rnd-6-6.5", "sieve": "+6-6.5", "mm": "1.70", "avgCt": "", "shapes": ["Round"], "label": "+6-6.5 (1.70)"},
    {"id": "sv-rnd-6.5-7", "sieve": "+6.5-7", "mm": "1.80", "avgCt": "", "shapes": ["Round"], "label": "+6.5-7 (1.80)"},
    {"id": "sv-rnd-7-7.5", "sieve": "+7-7.5", "mm": "1.90", "avgCt": "", "shapes": ["Round"], "label": "+7-7.5 (1.90)"},
    {"id": "sv-rnd-7.5-8", "sieve": "+7.5-8", "mm": "2.00", "avgCt": "", "shapes": ["Round"], "label": "+7.5-8 (2.00)"},
    {"id": "sv-rnd-8-8.5", "sieve": "+8-8.5", "mm": "2.10", "avgCt": "", "shapes": ["Round"], "label": "+8-8.5 (2.10)"},
    {"id": "sv-rnd-8.5-9", "sieve": "+8.5-9", "mm": "2.20", "avgCt": "", "shapes": ["Round"], "label": "+8.5-9 (2.20)"},
    {"id": "sv-rnd-9-9.5", "sieve": "+9-9.5", "mm": "2.30", "avgCt": "", "shapes": ["Round"], "label": "+9-9.5 (2.30)"},
    {"id": "sv-rnd-9.5-10", "sieve": "+9.5-10", "mm": "2.40", "avgCt": "", "shapes": ["Round"], "label": "+9.5-10 (2.40)"},
    {"id": "sv-rnd-10-10.5", "sieve": "+10-10.5", "mm": "2.50", "avgCt": "", "shapes": ["Round"], "label": "+10-10.5 (2.50)"},
    {"id": "sv-rnd-10.5-11", "sieve": "+10.5-11", "mm": "2.60", "avgCt": "", "shapes": ["Round"], "label": "+10.5-11 (2.60)"},
    {"id": "sv-rnd-11-11.5", "sieve": "+11-11.5", "mm": "2.70", "avgCt": "", "shapes": ["Round"], "label": "+11-11.5 (2.70)"},
    {"id": "sv-rnd-11.5-12", "sieve": "+11.5-12", "mm": "2.80", "avgCt": "", "shapes": ["Round"], "label": "+11.5-12 (2.80)"},
    {"id": "sv-rnd-12-12.5", "sieve": "+12-12.5", "mm": "2.90", "avgCt": "", "shapes": ["Round"], "label": "+12-12.5 (2.90)"},
    {"id": "sv-rnd-12.5-13", "sieve": "+12.5-13", "mm": "3.00", "avgCt": "", "shapes": ["Round"], "label": "+12.5-13 (3.00)"},
    {"id": "sv-rnd-13-13.5", "sieve": "+13-13.5", "mm": "3.10", "avgCt": "", "shapes": ["Round"], "label": "+13-13.5 (3.10)"},
    {"id": "sv-rnd-13.5-14", "sieve": "+13.5-14", "mm": "3.20", "avgCt": "", "shapes": ["Round"], "label": "+13.5-14 (3.20)"},
    {"id": "sv-rnd-14-14.5", "sieve": "+14-14.5", "mm": "3.30", "avgCt": "", "shapes": ["Round"], "label": "+14-14.5 (3.30)"},
    {"id": "sv-rnd-14.5-15", "sieve": "+14.5-15", "mm": "3.40", "avgCt": "", "shapes": ["Round"], "label": "+14.5-15 (3.40)"},
    {"id": "sv-rnd-15-15.5", "sieve": "+15-15.5", "mm": "3.50", "avgCt": "", "shapes": ["Round"], "label": "+15-15.5 (3.50)"},
    {"id": "sv-rnd-15.5-16", "sieve": "+15.5-16", "mm": "3.60", "avgCt": "", "shapes": ["Round"], "label": "+15.5-16 (3.60)"},
    {"id": "sv-rnd-16-16.5", "sieve": "+16-16.5", "mm": "3.70", "avgCt": "", "shapes": ["Round"], "label": "+16-16.5 (3.70)"},
    {"id": "sv-rnd-16.5-17", "sieve": "+16.5-17", "mm": "3.80", "avgCt": "", "shapes": ["Round"], "label": "+16.5-17 (3.80)"},
    # Round Solitaire presets
    {"id": "sv-rnd-sol05", "sieve": "Solitaire 0.50 Ct", "mm": "5.10 mm", "avgCt": "0.500", "shapes": ["Round"], "label": "Solitaire 0.50 Ct (5.10 mm)"},
    {"id": "sv-rnd-sol10", "sieve": "Solitaire 1.00 Ct", "mm": "6.50 mm", "avgCt": "1.000", "shapes": ["Round"], "label": "Solitaire 1.00 Ct (6.50 mm)"},
    # Pear calibrated sizes
    {"id": "sv-pear-3525", "sieve": "Pear 3.5x2.5", "mm": "3.50 x 2.50 mm", "avgCt": "0.110", "shapes": ["Pear"], "label": "Pear 3.5x2.5 (3.50 x 2.50 mm)"},
    {"id": "sv-pear-4025", "sieve": "Pear 4x2.5", "mm": "4.00 x 2.50 mm", "avgCt": "0.130", "shapes": ["Pear"], "label": "Pear 4x2.5 (4.00 x 2.50 mm)"},
    {"id": "sv-pear-5030", "sieve": "Pear 5x3", "mm": "5.00 x 3.00 mm", "avgCt": "0.250", "shapes": ["Pear"], "label": "Pear 5x3 (5.00 x 3.00 mm)"},
    {"id": "sv-pear-6040", "sieve": "Pear 6x4", "mm": "6.00 x 4.00 mm", "avgCt": "0.450", "shapes": ["Pear"], "label": "Pear 6x4 (6.00 x 4.00 mm)"},
    {"id": "sv-pear-7050", "sieve": "Pear 7x5", "mm": "7.00 x 5.00 mm", "avgCt": "0.750", "shapes": ["Pear"], "label": "Pear 7x5 (7.00 x 5.00 mm)"},
    {"id": "sv-pear-8050", "sieve": "Pear 8x5", "mm": "8.00 x 5.00 mm", "avgCt": "1.000", "shapes": ["Pear"], "label": "Pear 8x5 (8.00 x 5.00 mm)"},
    # Oval calibrated sizes
    {"id": "sv-oval-4030", "sieve": "Oval 4x3", "mm": "4.00 x 3.00 mm", "avgCt": "0.200", "shapes": ["Oval"], "label": "Oval 4x3 (4.00 x 3.00 mm)"},
    {"id": "sv-oval-5030", "sieve": "Oval 5x3", "mm": "5.00 x 3.00 mm", "avgCt": "0.280", "shapes": ["Oval"], "label": "Oval 5x3 (5.00 x 3.00 mm)"},
    {"id": "sv-oval-6040", "sieve": "Oval 6x4", "mm": "6.00 x 4.00 mm", "avgCt": "0.500", "shapes": ["Oval"], "label": "Oval 6x4 (6.00 x 4.00 mm)"},
    {"id": "sv-oval-7050", "sieve": "Oval 7x5", "mm": "7.00 x 5.00 mm", "avgCt": "0.850", "shapes": ["Oval"], "label": "Oval 7x5 (7.00 x 5.00 mm)"},
    {"id": "sv-oval-8060", "sieve": "Oval 8x6", "mm": "8.00 x 6.00 mm", "avgCt": "1.300", "shapes": ["Oval"], "label": "Oval 8x6 (8.00 x 6.00 mm)"},
    # Princess / Square calibrated sizes
    {"id": "sv-prn-2020", "sieve": "Princess 2x2", "mm": "2.00 x 2.00 mm", "avgCt": "0.050", "shapes": ["Princess", "Square"], "label": "Princess 2x2 (2.00 x 2.00 mm)"},
    {"id": "sv-prn-2525", "sieve": "Princess 2.5x2.5", "mm": "2.50 x 2.50 mm", "avgCt": "0.090", "shapes": ["Princess", "Square"], "label": "Princess 2.5x2.5 (2.50 x 2.50 mm)"},
    {"id": "sv-prn-3030", "sieve": "Princess 3x3", "mm": "3.00 x 3.00 mm", "avgCt": "0.170", "shapes": ["Princess", "Square"], "label": "Princess 3x3 (3.00 x 3.00 mm)"},
    {"id": "sv-prn-4040", "sieve": "Princess 4x4", "mm": "4.00 x 4.00 mm", "avgCt": "0.400", "shapes": ["Princess", "Square"], "label": "Princess 4x4 (4.00 x 4.00 mm)"},
    {"id": "sv-prn-5050", "sieve": "Princess 5x5", "mm": "5.00 x 5.00 mm", "avgCt": "0.750", "shapes": ["Princess", "Square"], "label": "Princess 5x5 (5.00 x 5.00 mm)"},
    # Marquise calibrated sizes
    {"id": "sv-mq-3517", "sieve": "Marquise 3.5x1.75", "mm": "3.50 x 1.75 mm", "avgCt": "0.060", "shapes": ["Marquise"], "label": "Marquise 3.5x1.75 (3.50 x 1.75 mm)"},
    {"id": "sv-mq-4020", "sieve": "Marquise 4x2", "mm": "4.00 x 2.00 mm", "avgCt": "0.090", "shapes": ["Marquise"], "label": "Marquise 4x2 (4.00 x 2.00 mm)"},
    {"id": "sv-mq-5025", "sieve": "Marquise 5x2.5", "mm": "5.00 x 2.50 mm", "avgCt": "0.180", "shapes": ["Marquise"], "label": "Marquise 5x2.5 (5.00 x 2.50 mm)"},
    {"id": "sv-mq-6030", "sieve": "Marquise 6x3", "mm": "6.00 x 3.00 mm", "avgCt": "0.300", "shapes": ["Marquise"], "label": "Marquise 6x3 (6.00 x 3.00 mm)"},
    {"id": "sv-mq-8040", "sieve": "Marquise 8x4", "mm": "8.00 x 4.00 mm", "avgCt": "0.700", "shapes": ["Marquise"], "label": "Marquise 8x4 (8.00 x 4.00 mm)"},
    # Emerald / Radiant / Asscher calibrated sizes
    {"id": "sv-emd-4030", "sieve": "Emerald 4x3", "mm": "4.00 x 3.00 mm", "avgCt": "0.220", "shapes": ["Emerald", "Radiant"], "label": "Emerald 4x3 (4.00 x 3.00 mm)"},
    {"id": "sv-emd-5035", "sieve": "Emerald 5x3.5", "mm": "5.00 x 3.50 mm", "avgCt": "0.380", "shapes": ["Emerald", "Radiant"], "label": "Emerald 5x3.5 (5.00 x 3.50 mm)"},
    {"id": "sv-emd-6040", "sieve": "Emerald 6x4", "mm": "6.00 x 4.00 mm", "avgCt": "0.550", "shapes": ["Emerald", "Radiant"], "label": "Emerald 6x4 (6.00 x 4.00 mm)"},
    {"id": "sv-emd-7050", "sieve": "Emerald 7x5", "mm": "7.00 x 5.00 mm", "avgCt": "1.000", "shapes": ["Emerald", "Radiant"], "label": "Emerald 7x5 (7.00 x 5.00 mm)"},
    {"id": "sv-ash-4545", "sieve": "Asscher 4.5x4.5", "mm": "4.50 x 4.50 mm", "avgCt": "0.500", "shapes": ["Asscher"], "label": "Asscher 4.5x4.5 (4.50 x 4.50 mm)"},
    {"id": "sv-ash-5555", "sieve": "Asscher 5.5x5.5", "mm": "5.50 x 5.50 mm", "avgCt": "1.000", "shapes": ["Asscher"], "label": "Asscher 5.5x5.5 (5.50 x 5.50 mm)"},
    # Baguette & Tapered Baguette sizes
    {"id": "sv-bag-2512", "sieve": "Baguette 2.5x1.25", "mm": "2.50 x 1.25 mm", "avgCt": "0.030", "shapes": ["Baguette", "Tapered Baguette"], "label": "Baguette 2.5x1.25 (2.50 x 1.25 mm)"},
    {"id": "sv-bag-3015", "sieve": "Baguette 3x1.5", "mm": "3.00 x 1.50 mm", "avgCt": "0.055", "shapes": ["Baguette", "Tapered Baguette"], "label": "Baguette 3x1.5 (3.00 x 1.50 mm)"},
    {"id": "sv-bag-4020", "sieve": "Baguette 4x2", "mm": "4.00 x 2.00 mm", "avgCt": "0.130", "shapes": ["Baguette", "Tapered Baguette"], "label": "Baguette 4x2 (4.00 x 2.00 mm)"},
    {"id": "sv-bag-5025", "sieve": "Baguette 5x2.5", "mm": "5.00 x 2.50 mm", "avgCt": "0.240", "shapes": ["Baguette", "Tapered Baguette"], "label": "Baguette 5x2.5 (5.00 x 2.50 mm)"},
    # Cushion / Heart / Trillion calibrated sizes
    {"id": "sv-cus-4040", "sieve": "Cushion 4x4", "mm": "4.00 x 4.00 mm", "avgCt": "0.350", "shapes": ["Cushion"], "label": "Cushion 4x4 (4.00 x 4.00 mm)"},
    {"id": "sv-cus-5050", "sieve": "Cushion 5x5", "mm": "5.00 x 5.00 mm", "avgCt": "0.700", "shapes": ["Cushion"], "label": "Cushion 5x5 (5.00 x 5.00 mm)"},
    {"id": "sv-cus-6060", "sieve": "Cushion 6x6", "mm": "6.00 x 6.00 mm", "avgCt": "1.200", "shapes": ["Cushion"], "label": "Cushion 6x6 (6.00 x 6.00 mm)"},
    {"id": "sv-hrt-4040", "sieve": "Heart 4x4", "mm": "4.00 x 4.00 mm", "avgCt": "0.280", "shapes": ["Heart"], "label": "Heart 4x4 (4.00 x 4.00 mm)"},
    {"id": "sv-hrt-5050", "sieve": "Heart 5x5", "mm": "5.00 x 5.00 mm", "avgCt": "0.520", "shapes": ["Heart"], "label": "Heart 5x5 (5.00 x 5.00 mm)"},
    {"id": "sv-hrt-6060", "sieve": "Heart 6x6", "mm": "6.00 x 6.00 mm", "avgCt": "0.950", "shapes": ["Heart"], "label": "Heart 6x6 (6.00 x 6.00 mm)"},
    {"id": "sv-tri-3030", "sieve": "Trillion 3x3", "mm": "3.00 x 3.00 mm", "avgCt": "0.120", "shapes": ["Trillion"], "label": "Trillion 3x3 (3.00 x 3.00 mm)"},
    {"id": "sv-tri-5050", "sieve": "Trillion 5x5", "mm": "5.00 x 5.00 mm", "avgCt": "0.480", "shapes": ["Trillion"], "label": "Trillion 5x5 (5.00 x 5.00 mm)"},
]

DEFAULT_METAL_PURITIES = [
    {"key": "24K", "label": "24 Karat Gold", "metal": "GOLD", "factor": 0.999, "purityPercentage": 99.9},
    {"key": "22K", "label": "22 Karat Gold", "metal": "GOLD", "factor": 0.916, "purityPercentage": 91.6},
    {"key": "18K", "label": "18 Karat Gold", "metal": "GOLD", "factor": 0.75, "purityPercentage": 75.0},
    {"key": "14K", "label": "14 Karat Gold", "metal": "GOLD", "factor": 0.585, "purityPercentage": 58.5},
    {"key": "10K", "label": "10 Karat Gold", "metal": "GOLD", "factor": 0.417, "purityPercentage": 41.7},
    {"key": "9K", "label": "9 Karat Gold", "metal": "GOLD", "factor": 0.375, "purityPercentage": 37.5},
    {"key": "999", "label": "Silver 999", "metal": "SILVER", "factor": 0.999, "purityPercentage": 99.9},
    {"key": "925", "label": "Silver 925", "metal": "SILVER", "factor": 0.925, "purityPercentage": 92.5},
]

DEFAULT_DYNAMIC_BRANCHES = {
    "diamond": {
        "colors": ["DEF", "EF", "GH", "IJ", "Fancy Yellow", "Black"],
        "clarities": ["FL/IF", "VVS", "VS", "SI", "I1"],
        "shapes": DEFAULT_DIAMOND_SHAPES,
        "classifications": ["Moissanite", "Lab-Grown (CVD)", "Natural Diamond"],
        "sieves": DEFAULT_DIAMOND_SIEVES,
        "mmSizes": [
            "0.70", "0.80", "0.90", "1.00", "1.10", "1.15", "1.20", "1.25", "1.30", "1.35", "1.40", "1.45",
            "1.50", "1.55", "1.60", "1.70", "1.80", "1.90", "2.00", "2.10", "2.20", "2.30", "2.40", "2.50",
            "2.60", "2.70", "2.80", "2.90", "3.00", "3.10", "3.20", "3.30", "3.40", "3.50", "3.60", "3.70",
            "3.80", "4.00", "4.25", "4.50", "4.75", "5.00", "5.50", "6.00", "6.50", "7.00", "7.50", "8.00",
            "9.00", "10.00",
        ],
    },
    "metal": {
        "purities": DEFAULT_METAL_PURITIES,
        "goldColors": ["Yellow Gold", "Rose Gold", "White Gold"],
        "silverColors": [
            "Pure Silver",
            "925 Sterling Silver",
            "Antique / Oxidised Silver",
            "White Rhodium",
            "Rose Plated Silver",
            "Gold Plated Silver",
        ],
    },
    "operations": {
        "paymentModes": ["Cash", "Bank Transfer", "GPay / UPI", "Cheque", "Card"],
        "bankAccounts": ["Primary Current Account"],
        "expenseCategories": [
            {"id": "Rent", "label": "Showroom / Office Rent", "icon": "Building2"},
            {"id": "Packaging", "label": "Packaging & Velvet Boxes", "icon": "Package"},
            {"id": "Salaries", "label": "Staff Salaries & Stipend", "icon": "Users"},
            {"id": "Utilities", "label": "Electricity & Internet", "icon": "Zap"},
            {"id": "Hospitality", "label": "Client Refreshments & Tea", "icon": "Coffee"},
            {"id": "Misc", "label": "Misc / Petty Cash", "icon": "Coins"},
        ],
        "partyTypes": [
            {"id": "ALL", "label": "All Parties"},
            {"id": "MANUFACTURER_KARIGAR", "label": "Karigar & Workshop"},
            {"id": "CUSTOMER", "label": "Customer Khata"},
            {"id": "BULLION_SUPPLIER", "label": "Bullion Suppliers"},
            {"id": "DIAMOND_SUPPLIER", "label": "Diamond Dealers"},
            {"id": "STAFF", "label": "Staff / Internal"},
        ],
        "cashDenominations": [500, 200, 100, 50, 20, 10, 5, 2, 1],
        "orderStages": [
            "BOOKED",
            "IN_FACTORY_PRODUCTION",
            "FACTORY_RECEIVED",
            "IN_STOCK",
            "DELIVERED",
            "COMPLETED_INVOICED",
        ],
        "courierPartners": [
            "BVC Logistics (Insured Fine Jewellery)",
            "Sequel Logistics (High-Value Secured)",
            "Blue Dart Express (Apex Insured)",
            "Store Pickup / Direct Handover",
            "Personal Safe Delivery (Studio Messenger)",
            "India Post Speed Post (Insured)",
        ],
        "rozmelInwardCategories": [
            "Customer Advance",
            "Counter Sale",
            "Capital Infusion",
            "Other Inward",
        ],
        "rozmelOutwardCategories": [
            "Karigar Labour",
            "Bullion / Metal Purchase",
            "Diamond Purchase",
            "Partner Upad (Drawings)",
            "Staff Salary Advance",
            "Office Expense",
            "Packaging & Courier",
            "CAD / CAM Service",
            "General Expense",
        ],
        "tdsSections": [
            {"code": "194C", "label": "194C - Contractors / Karigar Job Work (1% / 2%)", "rate": 1.0},
            {"code": "194H", "label": "194H - Commission & Brokerage (5%)", "rate": 5.0},
            {"code": "194J", "label": "194J - CAD / Professional Fees (10%)", "rate": 10.0},
            {"code": "206C(1H)", "label": "206C(1H) - TCS on High-Value Bullion / Sale (0.1%)", "rate": 0.1},
        ],
        "insuranceTypes": ["JEWELLERS_BLOCK", "TRANSIT", "VAULT_ALL_RISK"],
    },
    "crm": {
        "b2bTiers": ["STANDARD", "SILVER_WHOLESALE", "GOLD_DEALER", "VIP_DISTRIBUTOR"],
        "notificationChannels": ["WHATSAPP", "SMS", "EMAIL"],
        "attendanceStatuses": ["PRESENT", "HALF_DAY", "ABSENT", "LEAVE"],
    },
    "billing": {
        "stateOptions": [
            {"code": "24", "label": "24 - Gujarat (Intra-State CGST + SGST)"},
            {"code": "27", "label": "27 - Maharashtra"},
            {"code": "07", "label": "07 - Delhi"},
            {"code": "29", "label": "29 - Karnataka"},
            {"code": "33", "label": "33 - Tamil Nadu"},
            {"code": "36", "label": "36 - Telangana"},
            {"code": "09", "label": "09 - Uttar Pradesh"},
            {"code": "08", "label": "08 - Rajasthan"},
            {"code": "19", "label": "19 - West Bengal"},
        ],
        "otherChargePresets": [
            {"title": "BIS Hallmarking Charges", "amount": 150},
            {"title": "Certification Fee (IGI/SGL)", "amount": 500},
            {"title": "Insured Delivery / Logistics", "amount": 350},
        ],
    },
    "oldGold": {
        "purityPresets": [
            {"label": "24K Fine (99.9%)", "pct": 99.9, "karat": "24K"},
            {"label": "22K Hallmark (91.6%)", "pct": 91.6, "karat": "22K"},
            {"label": "18K Fine (75.0%)", "pct": 75.0, "karat": "18K"},
            {"label": "14K Gold (58.5%)", "pct": 58.5, "karat": "14K"},
        ],
        "idProofTypes": ["Aadhaar Card", "PAN Card", "Passport", "Driving License", "Voter ID"],
    },
    "inventory": {
        "statusOptions": DEFAULT_INVENTORY_STATUS_OPTIONS,
        "bullionTypes": [
            "24K Fine Gold Bar (999.0)",
            "24K Fine Gold Biscuit (995.0)",
            "22K Raw Casting Grain (916.0)",
            "18K Alloy Casting Grain (750.0)",
            "Melted Scrap & Old Gold Exchange (Refined)",
        ],
        "locations": [
            "Main Safe Vault",
            "Display Counter A",
            "Display Counter B",
            "Showroom Safe Box A",
            "Diamond Safe",
            "Gem Vault Drawer",
        ],
        "certificateLabs": ["IGI", "GIA", "SGL", "HRD"],
        "assortmentActions": ["SPLIT_PARCEL", "MERGE_PACKETS", "SIEVE_SORT"],
        "workshopRecoveryTypes": ["FILING_GHAT", "POLISHING_DUST", "SPRUE_BUTTON"],
    },
}


def _ensure_shape_tagged_sieves(sieves):
    """Ensure legacy untagged sieve rows have shape tags and fancy-shape calibrated presets exist."""
    rows = [dict(row) if isinstance(row, dict) else {"sieve": str(row), "label": str(row)} for row in (sieves or [])]
    if not rows:
        return deepcopy(DEFAULT_DIAMOND_SIEVES)
    has_any_shape_tag = any(isinstance(r, dict) and ("shapes" in r or "shape" in r) for r in rows)
    if not has_any_shape_tag:
        for r in rows:
            text = f"{r.get('sieve', '')} {r.get('mm', '')}".lower()
            if "x" not in text and "×" not in text:
                r["shapes"] = ["Round"]
        seen_ids = {str(r.get("id") or r.get("sieve") or "").casefold() for r in rows}
        for preset in DEFAULT_DIAMOND_SIEVES:
            ident = str(preset.get("id") or preset.get("sieve") or "").casefold()
            sieve_name = str(preset.get("sieve") or "").casefold()
            if ident not in seen_ids and sieve_name not in seen_ids:
                rows.append(deepcopy(preset))
                seen_ids.add(ident)
                seen_ids.add(sieve_name)
    return rows


# Tax and compliance values the shop can change in Settings > Company & Tax.
# These are only the starting values: every screen and rule reads the saved ones.
DEFAULT_TAX_VALUES = {
    "hsnCode": "7113",               # jewellery sold
    "hsnGoldBullion": "7108",
    "hsnSilverBullion": "7106",
    "hsnDiamonds": "7102",           # natural diamonds
    "hsnLabDiamonds": "7104",        # lab-grown diamonds
    "cashReceiptLimit": 200000,      # Income Tax sec 269ST: cash on one bill must stay below this
    "panRequiredAbove": 200000,      # PMLA KYC: PAN / GSTIN needed for bills of this value or more
}


def tax_value(key, settings_data=None):
    """A tax / compliance value from Settings (falls back to its starting value)."""
    data = settings_data if settings_data is not None else get_settings_data()
    value = (data.get("tax") or {}).get(key)
    return DEFAULT_TAX_VALUES.get(key) if value in (None, "") else value


def tax_amount(key, settings_data=None):
    try:
        return float(tax_value(key, settings_data) or 0)
    except (TypeError, ValueError):
        return float(DEFAULT_TAX_VALUES.get(key) or 0)


def _apply_dynamic_defaults(data):
    company = data.setdefault("company", {})
    if not str(company.get("shortCode") or "").strip():
        company["shortCode"] = "KW"
    tax = data.setdefault("tax", {})
    for key, default_val in DEFAULT_TAX_VALUES.items():
        if tax.get(key) in (None, ""):
            tax[key] = default_val
    for section, defaults_map in DEFAULT_DYNAMIC_BRANCHES.items():
        branch = data.setdefault(section, {})
        for key, default_val in defaults_map.items():
            if key not in branch or branch[key] is None:
                branch[key] = deepcopy(default_val)
    # A metal with no purity saved (e.g. silver on an older setup) gets its starting
    # masters, so silver screens always have purities to pick from.
    purities = data["metal"]["purities"]
    saved_metals = {str(p.get("metal") or "GOLD").upper() for p in purities if isinstance(p, dict)}
    for preset in DEFAULT_METAL_PURITIES:
        if preset["metal"] not in saved_metals:
            purities.append(deepcopy(preset))
    diamond = data.setdefault("diamond", {})
    diamond["sieves"] = _ensure_shape_tagged_sieves(diamond.get("sieves"))
    jewellery = data.setdefault("jewellery", {})
    if not jewellery.get("erpCategories") and jewellery.get("categories"):
        jewellery["erpCategories"] = deepcopy(jewellery["categories"])
    return data


def get_settings_record():
    record, _ = ERPSettings.objects.get_or_create(key="default", defaults={"data": {}, "gst_rate": 3})
    return record


def get_settings_data():
    data = deepcopy(get_settings_record().data or {})
    data.setdefault("access", {})["roles"] = _master_roles_payload()
    return _apply_dynamic_defaults(data)


@transaction.atomic
def update_settings(payload):
    record = get_settings_record()
    settings_data = merge(record.data, dict(payload))
    if isinstance(payload.get("tax"), dict) and "gstRate" in payload["tax"]:
        try:
            rate = float(settings_data["tax"].get("gstRate", 0))
        except (TypeError, ValueError):
            return None, "GST rate must be between 0 and 100."
        if not 0 <= rate <= 100:
            return None, "GST rate must be between 0 and 100."
        settings_data["tax"]["gstRate"] = rate
        record.gst_rate = rate
    settings_data["updatedAt"] = now_iso()
    record.data = settings_data
    record.save(update_fields=["data", "gst_rate", "updated_at"])
    return settings_data, None


@transaction.atomic
def reset_settings_to_defaults():
    """Restore factory default dynamic option lists while preserving Company/Tax/Categories/Backup config."""
    record = get_settings_record()
    existing = deepcopy(record.data or {})
    reset_data = {}
    for preserve_key in ("company", "tax", "integrations", "pricing", "access", "jewellery", "backupSchedule"):
        if existing.get(preserve_key):
            reset_data[preserve_key] = existing[preserve_key]
    reset_data = _apply_dynamic_defaults(reset_data)
    reset_data["updatedAt"] = now_iso()
    record.data = reset_data
    record.save(update_fields=["data", "updated_at"])
    return get_settings_data()


def _settings_list(settings_data, category, option_type, create=False):
    branch = settings_data.get(category)
    if branch is None and create and (category, option_type) in CREATABLE_LISTS:
        branch = settings_data.setdefault(category, {})
    if not isinstance(branch, dict):
        return None
    rows = branch.get(option_type)
    if rows is None and create and (category, option_type) in CREATABLE_LISTS:
        rows = branch.setdefault(option_type, [])
    return rows if isinstance(rows, list) else None


@transaction.atomic
def add_setting_option(category, option_type, requested_item, is_superuser=False):
    record = get_settings_record()
    settings_data = _apply_dynamic_defaults(deepcopy(record.data or {}))
    if (category, option_type) == ("access", "roles"):
        if not is_superuser:
            return None, "Only an Admin login can add ERP roles in Masters."
        if isinstance(requested_item, dict):
            raw_name = requested_item.get("name") or requested_item.get("label") or ""
            raw_rank = requested_item.get("rank", 10)
        else:
            raw_name = str(requested_item or "")
            raw_rank = 10
        name = str(raw_name).strip()
        key = _role_slug(name)
        if not name or not key or key == "superuser":
            return None, "Enter a valid unique role name."
        if ERPRole.objects.filter(key=key).exists() or ERPRole.objects.filter(name__iexact=name).exists():
            return None, f"Role '{name}' already exists in Masters."
        try:
            rank = int(raw_rank)
        except (TypeError, ValueError):
            rank = 10
        ERPRole.objects.create(key=key, name=name, rank=rank, permissions={})
        roles_payload = _master_roles_payload()
        settings_data.setdefault("access", {})["roles"] = roles_payload
        settings_data["updatedAt"] = now_iso()
        record.data = settings_data
        record.save(update_fields=["data", "updated_at"])
        return roles_payload, None

    rows = _settings_list(settings_data, category, option_type, create=True)
    if rows is None:
        return None, f"Configuration path {category}.{option_type} not found"
    item = requested_item if isinstance(requested_item, dict) else str(requested_item).strip()
    if not isinstance(item, dict) and not item:
        return None, "Item cannot be empty"
    exists = any(
        (isinstance(existing, dict) and isinstance(item, dict)
         and any(item.get(key) is not None and existing.get(key) == item.get(key)
                 for key in ("id", "sieve", "key")))
        or (isinstance(existing, str) and isinstance(item, str)
            and existing.casefold() == item.casefold())
        or existing == item
        for existing in rows
    )
    if exists:
        return None, "Item already exists in list"
    new_item = {**item, "id": item.get("id") or f"custom-{int(time() * 1000)}"} if isinstance(item, dict) else item
    rows.append(new_item)
    settings_data["updatedAt"] = now_iso()
    record.data = settings_data
    record.save(update_fields=["data", "updated_at"])
    return list(rows), None


@transaction.atomic
def remove_setting_option(category, option_type, identifier, is_superuser=False):
    record = get_settings_record()
    settings_data = _apply_dynamic_defaults(deepcopy(record.data or {}))
    if (category, option_type) == ("access", "roles"):
        if not is_superuser:
            return None, "Only an Admin login can remove ERP roles from Masters."
        ident = str(identifier or "").strip()
        role = ERPRole.objects.filter(key=ident).first() or ERPRole.objects.filter(name__iexact=ident).first()
        if not role:
            return None, f"Role '{ident}' not found in Masters."
        ERPRoleAssignment.objects.filter(role=role).delete()
        role.delete()
        roles_payload = _master_roles_payload()
        settings_data.setdefault("access", {})["roles"] = roles_payload
        settings_data["updatedAt"] = now_iso()
        record.data = settings_data
        record.save(update_fields=["data", "updated_at"])
        return roles_payload, None

    rows = _settings_list(settings_data, category, option_type)
    if rows is None:
        return None, f"Configuration path {category}.{option_type} not found"
    kept = [
        item for item in rows
        if not (any(str(item.get(key)) == identifier for key in ("id", "sieve", "key", "label"))
                if isinstance(item, dict) else str(item) == identifier)
    ]
    if len(rows) == len(kept):
        return None, f"Item {identifier} not found in {option_type}"
    settings_data[category][option_type] = kept
    settings_data["updatedAt"] = now_iso()
    record.data = settings_data
    record.save(update_fields=["data", "updated_at"])
    return kept, None
