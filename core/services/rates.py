import re
import threading
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests
from django.conf import settings
from django.db import transaction

from core.base import now_iso
from core.models import LiveMetalRate
from core.services.settings import get_settings_data

_LIVE_CACHE_SECONDS = 15
_live_cache = {"payload": None, "fetched_at": 0.0}
_live_cache_lock = threading.Lock()


def number(value):
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def get_rates_record():
    record, _ = LiveMetalRate.objects.get_or_create(key="default")
    return record


def serialize_rates(record):
    provider_rates = dict(record.provider_rates or {})
    live_gold = number(provider_rates.get("liveGold24k"))
    live_silver = number(provider_rates.get("liveSilver"))
    data = {
        "gold24k": float(record.gold_24k),
        "gold22k": float(record.gold_22k),
        "gold18k": float(record.gold_18k),
        "gold14k": float(record.gold_14k),
        "gold10k": float(record.gold_10k),
        "silver": float(record.silver),
        "moissanitePerCarat": float(record.moissanite_per_carat),
        "labGrownPerCarat": float(record.lab_grown_per_carat),
        "naturalDiamondPerCarat": float(record.natural_diamond_per_carat),
        "source": record.source,
        "sourceRow": record.source_row,
        "providerRates": provider_rates,
        "marketFeed": {
            "gold24k": live_gold if live_gold is not None else float(record.gold_24k),
            "silver": live_silver if live_silver is not None else float(record.silver),
            "updatedAt": provider_rates.get("liveUpdatedAt") or (record.last_updated.isoformat() if record.last_updated else now_iso()),
        },
        "lastUpdated": record.last_updated.isoformat() if record.last_updated else now_iso(),
        **(record.extra_rates or {}),
    }
    # Silver purities from the masters (999, 925, ...): rate per gram of each.
    from core.metals import silver_purity_rates

    try:
        settings_data = get_settings_data() or {}
    except Exception:  # noqa: BLE001 - no masters readable (e.g. no database): rates still serialize
        settings_data = {}
    data["silverRatesTyped"] = dict((record.extra_rates or {}).get("silverRates") or {})  # typed by hand
    data["silverRates"] = silver_purity_rates(
        {"silver": data["silver"], "silverRates": (record.extra_rates or {}).get("silverRates") or {}},
        settings_data,
    )
    return data


# ERP rate field -> storefront pricing.MetalRate purity. Gold only: the ERP's
# silver figure is fine silver, while the storefront prices S925/PT950 on
# their own rates, so those stay managed in the store admin.
STOREFRONT_GOLD_PURITIES = {
    "24K": "gold_24k",
    "22K": "gold_22k",
    "18K": "gold_18k",
    "14K": "gold_14k",
    "10K": "gold_10k",
}


def sync_storefront_rates(record=None):
    """Copy the ERP's gold rates onto the storefront price table.

    The ERP (LiveMetalRate) is the authoritative rate; the website prices
    every product from pricing.MetalRate. Without this they drift apart and
    a rate update in the ERP never reaches online prices.
    """
    from pricing.models import MetalRate

    record = record or get_rates_record()
    rates = {purity: getattr(record, field) for purity, field in STOREFRONT_GOLD_PURITIES.items()}
    nine = number((record.extra_rates or {}).get("gold9k"))
    if nine:
        rates["9K"] = Decimal(str(nine))
    synced = {}
    for purity, value in rates.items():
        value = Decimal(str(value or 0))
        if value > 0:
            MetalRate.objects.update_or_create(purity=purity, defaults={"rate_per_gram": value})
            synced[purity] = float(value)
    return synced


def get_rates_dict():
    return serialize_rates(get_rates_record())


def purity_rates(gold, rates, config):
    result = {}
    purities = (config.get("metal") or {}).get("purities", [])
    if not purities:
        purities = [
            {"key": "22K", "factor": 0.916},
            {"key": "18K", "factor": 0.75},
            {"key": "14K", "factor": 0.585},
            {"key": "10K", "factor": 0.417},
        ]
    for purity in purities:
        match = re.match(r"^(\d+)K$", str(purity.get("key", "")), re.I)
        if not match or int(match.group(1)) == 24:
            continue
        field = f"gold{match.group(1)}k"
        manual = number(rates.get(field))
        factor = number(purity.get("factor")) or (number(purity.get("purityPercentage")) or 0) / 100
        if manual and manual > 0:
            result[field] = manual
        elif factor > 0:
            result[field] = round(gold * factor)
    return result


def _apply_purity_fields(record, computed):
    mapping = {
        "gold22k": "gold_22k",
        "gold18k": "gold_18k",
        "gold14k": "gold_14k",
        "gold10k": "gold_10k",
    }
    extra = dict(record.extra_rates or {})
    for key, val in computed.items():
        if key in mapping:
            setattr(record, mapping[key], Decimal(str(val)))
        else:
            extra[key] = val
    record.extra_rates = extra


@transaction.atomic
def update_manual_rates(body):
    record = get_rates_record()
    gold = number(body.get("gold24k"))
    if "gold24k" in body and body.get("gold24k") != "":
        if gold is None or gold <= 0:
            return None
        record.gold_24k = Decimal(str(gold))
        computed = purity_rates(gold, body, get_settings_data())
        if number(body.get("gold9k")) and "gold9k" not in computed:
            computed["gold9k"] = number(body.get("gold9k"))
        _apply_purity_fields(record, computed)
    for api_key, field_name in (
        ("silver", "silver"),
        ("moissanitePerCarat", "moissanite_per_carat"),
        ("labGrownPerCarat", "lab_grown_per_carat"),
        ("naturalDiamondPerCarat", "natural_diamond_per_carat"),
    ):
        value = number(body.get(api_key))
        if value is not None:
            setattr(record, field_name, Decimal(str(value)))
    cz = number(body.get("czPerCarat"))
    if cz is not None and cz >= 0:
        # CZ has no column of its own; the website reads it from here.
        record.extra_rates = {**(record.extra_rates or {}), "czPerCarat": cz}
    if isinstance(body.get("silverRates"), dict):
        # Silver purity rates typed by hand; an empty / 0 value goes back to "fine rate x purity".
        extra = dict(record.extra_rates or {})
        typed = dict(extra.get("silverRates") or {})
        for key, value in body["silverRates"].items():
            key = str(key or "").strip().upper()
            rate = number(value)
            if not key:
                continue
            if rate and rate > 0:
                typed[key] = rate
            else:
                typed.pop(key, None)
        extra["silverRates"] = typed
        record.extra_rates = extra
    record.source = "manual"
    record.save()
    sync_storefront_rates(record)
    with _live_cache_lock:
        _live_cache["payload"] = None
    return serialize_rates(record)


@transaction.atomic
def save_live_rates(parsed):
    record = get_rates_record()
    provider = dict(parsed.get("providerRates") or {})
    provider["liveGold24k"] = parsed["gold24k"]
    provider["liveSilver"] = parsed["silver"]
    provider["liveUpdatedAt"] = now_iso()
    record.provider_rates = provider
    record.source_row = parsed["sourceRow"]

    # Fluctuating feed is for reference display only; never overwrite user-entered/existing rates
    if float(record.gold_24k or 0) <= 0:
        record.gold_24k = Decimal(str(parsed["gold24k"]))
        computed = purity_rates(parsed["gold24k"], serialize_rates(record), get_settings_data())
        _apply_purity_fields(record, computed)
        if not record.source:
            record.source = "moonstar-broadcast"
    if float(record.silver or 0) <= 0 and parsed["silver"] is not None:
        record.silver = Decimal(str(parsed["silver"]))

    record.save()
    return serialize_rates(record)


def _numbers(text):
    return [float(value.replace(",", "")) for value in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)]


def _row(lines, pattern):
    line = next((item for item in lines if re.search(pattern, item, re.I)), None)
    if not line:
        return None
    values = _numbers(re.sub(r"^.*?" + pattern, "", line, count=1, flags=re.I))
    return {
        "label": line,
        "bid": values[0] if len(values) > 0 else None,
        "ask": values[1] if len(values) > 1 else None,
        "high": values[2] if len(values) > 2 else None,
        "low": values[3] if len(values) > 3 else None,
        "values": values,
    }


def parse_broadcast_feed(body):
    text = re.sub(r"<[^>]*>", " ", str(body))
    text = re.sub(r"&nbsp;", " ", text, flags=re.I)
    lines = [
        re.sub(r"\s+", " ", line).strip()
        for line in re.split(r"\r?\n|\s+(?=\d{4,}\s+(?:GOLD|SILVER|INR)\b)", text, flags=re.I)
    ]
    lines = [line for line in lines if line]
    candidates = [
        line for line in lines
        if re.search(r"\bGOLD\s+999\b", line, re.I)
        and not re.search(r"\b20\s*[-–]\s*45\s*g\b|\bT\s*\+\s*0\b", line, re.I)
    ]
    selected = next((line for line in candidates if re.search(r"\b(?:TODAY|READY)\b", line, re.I)), None)
    selected = selected or next((line for line in candidates if re.search(r"\b(?:INCL|INCLUSIVE|EXCL|EXCLUSIVE|WITH|WITHOUT)\b", line, re.I)), None)
    selected = selected or (candidates[0] if candidates else None)
    if not selected:
        raise ValueError("Live feed did not contain a GOLD 999 rate row.")
    values = _numbers(selected[re.search(r"\bGOLD\s+999\b", selected, re.I).end():])
    bid = values[0] if values else None
    if not bid or not settings.LIVE_RATE_PER_GRAM_DIVISOR:
        raise ValueError("Live feed did not contain a valid GOLD 999 rate row.")
    treatment = (
        "inclusive" if re.search(r"\b(?:INCL|INCLUSIVE|WITH)\s+GST\b", selected, re.I)
        else "exclusive" if re.search(r"\b(?:EXCL|EXCLUSIVE)\s+GST\b|\bWITHOUT\s+GST\b", selected, re.I)
        else "unspecified"
    )
    gold = {
        "label": selected, "bid": bid,
        "ask": values[1] if len(values) > 1 else None,
        "high": values[2] if len(values) > 2 else None,
        "low": values[3] if len(values) > 3 else None,
        "values": values, "gstTreatment": treatment,
    }
    silver_futures = _row(lines, r"SILVER\s+FUT")
    silver = round(silver_futures["bid"] / 1000, 2) if silver_futures and silver_futures["bid"] else None
    provider = {
        "goldUsd": _row(lines, r"GOLD\s+\(\$\)"),
        "silverUsd": _row(lines, r"SILVER\s+\(\$\)"),
        "usdInr": _row(lines, r"INR\b"),
        "goldFutures": _row(lines, r"GOLD\s+FUT"),
        "silverFutures": silver_futures,
        "gold999Today": gold,
        "gold999T045g": _row(lines, r"GOLD\s+999\s+INCL\s+GST\s+20-45G\s+\(T\+0\)"),
        "gold995": _row(lines, r"GOLD\s+99\.5\s+INCL\s+GST"),
    }
    return {
        "gold24k": round(bid / settings.LIVE_RATE_PER_GRAM_DIVISOR),
        "silver": silver,
        "providerRates": provider,
        "sourceRow": selected,
    }


def _live_feed_url():
    parts = urlsplit(settings.LIVE_RATE_FEED_URL)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["_"] = str(int(datetime.now(timezone.utc).timestamp() * 1000))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def fetch_live_rates():
    with _live_cache_lock:
        now = datetime.now(timezone.utc).timestamp()
        if _live_cache["payload"] and now - _live_cache["fetched_at"] < _LIVE_CACHE_SECONDS:
            return _live_cache["payload"]
        response = requests.get(
            _live_feed_url(),
            timeout=(3, 8),
            headers={
                "Accept": "text/plain, application/xml, text/xml, */*",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://www.moonstarinc.net/LiveRates.html",
                "Connection": "close",
            },
        )
        response.raise_for_status()
        parsed = parse_broadcast_feed(response.text)
        saved = save_live_rates(parsed)
        sync_storefront_rates()
        payload = {"success": True, "data": saved, "source": "moonstar-broadcast", "lastUpdated": saved["lastUpdated"]}
        _live_cache.update(payload=payload, fetched_at=datetime.now(timezone.utc).timestamp())
        return payload
