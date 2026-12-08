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
    ("diamond", "colors"),
    ("diamond", "clarities"),
    ("diamond", "shapes"),
    ("diamond", "classifications"),
    ("diamond", "sieves"),
    ("diamond", "mmSizes"),
    ("operations", "paymentModes"),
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

DEFAULT_DYNAMIC_BRANCHES = {
    "operations": {
        "paymentModes": ["Cash", "Bank Transfer", "GPay / UPI", "Cheque", "Card"],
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


def _apply_dynamic_defaults(data):
    for section, defaults_map in DEFAULT_DYNAMIC_BRANCHES.items():
        branch = data.setdefault(section, {})
        for key, default_val in defaults_map.items():
            if not branch.get(key):
                branch[key] = deepcopy(default_val)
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
    """Restore factory default dynamic option lists while preserving Company/Tax identity."""
    record = get_settings_record()
    existing = deepcopy(record.data or {})
    reset_data = {}
    for preserve_key in ("company", "tax", "integrations", "pricing", "access"):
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
