from copy import deepcopy
from time import time
from django.db import transaction
from core.base import now_iso
from core.models import ERPSettings


def merge(existing, updates):
    result = deepcopy(existing or {})
    for key, value in (updates or {}).items():
        result[key] = merge(result.get(key, {}), value) if isinstance(value, dict) else value
    return result


CREATABLE_LISTS = {
    ("jewellery", "categories"),
    ("metal", "purities"),
    ("metal", "goldColors"),
    ("diamond", "colors"),
    ("diamond", "clarities"),
    ("diamond", "shapes"),
    ("diamond", "classifications"),
    ("diamond", "sieves"),
    ("diamond", "mmSizes"),
}


def get_settings_record():
    record, _ = ERPSettings.objects.get_or_create(key="default", defaults={"data": {}, "gst_rate": 3})
    return record


def get_settings_data():
    return dict(get_settings_record().data or {})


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
def add_setting_option(category, option_type, requested_item):
    record = get_settings_record()
    settings_data = deepcopy(record.data or {})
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
def remove_setting_option(category, option_type, identifier):
    record = get_settings_record()
    settings_data = deepcopy(record.data or {})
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
