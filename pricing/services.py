import re
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

GST_RATE = Decimal('0.03')  # 3% GST on jewellery in India

DEFAULT_RATES = {
    '24K': Decimal('12800'),
    '22K': Decimal('11730'),
    '18K': Decimal('9600'),
    '14K': Decimal('7470'),
    '10K': Decimal('12800') * Decimal('0.42'),
    '9K': Decimal('12800') * Decimal('0.38'),
    'PT950': Decimal('4200'),
    'S925': Decimal('110'),
}


# Rates looked up during one request, so a product listing prices every
# variant with one query per purity instead of one per variant. Scoped to a
# request (see MetalRateMemoMiddleware) so a rate change is seen at once.
_rate_memo: ContextVar[dict | None] = ContextVar('metal_rate_memo', default=None)


@contextmanager
def metal_rate_memo():
    token = _rate_memo.set({})
    try:
        yield
    finally:
        _rate_memo.reset(token)


def get_metal_rate(purity: str) -> Decimal:
    from .models import MetalRate
    memo = _rate_memo.get()
    if memo is not None and purity in memo:
        return memo[purity]
    rate_obj = MetalRate.objects.filter(purity=purity).first()
    rate = Decimal(rate_obj.rate_per_gram) if rate_obj else DEFAULT_RATES.get(purity, Decimal('10000'))
    if memo is not None:
        memo[purity] = rate
    return rate


def get_shipping_fee() -> Decimal:
    """Return the single admin-managed delivery fee applied store-wide."""
    from .models import StoreShippingSettings
    settings = StoreShippingSettings.objects.filter(key='default').first()
    return Decimal(settings.shipping_fee) if settings else Decimal('0')


DEFAULT_GIFT_WRAP_FEE = 50


def get_gift_wrap_fee() -> Decimal:
    """Return the admin-managed gift box & greeting card charge (defaults to ₹50)."""
    from core.models import ERPSettings
    row = ERPSettings.objects.filter(key='storefront_gift').first()
    if row and isinstance(row.data, dict) and 'gift_wrap_fee' in row.data:
        try:
            return Decimal(max(0, int(row.data['gift_wrap_fee'])))
        except (InvalidOperation, TypeError, ValueError):
            pass
    return Decimal(DEFAULT_GIFT_WRAP_FEE)


def set_gift_wrap_fee(fee: int) -> int:
    """Persist the admin-managed gift wrap fee in ERPSettings."""
    from core.models import ERPSettings
    clean_fee = max(0, int(fee))
    row, _ = ERPSettings.objects.get_or_create(
        key='storefront_gift',
        defaults={'data': {'gift_wrap_fee': clean_fee}},
    )
    data = dict(row.data or {})
    data['gift_wrap_fee'] = clean_fee
    row.data = data
    row.save(update_fields=['data', 'updated_at'])
    return clean_fee


DEFAULT_GIFT_WRAPS = [
    {'id': 'Signature Ivory Box', 'title': 'Signature Ivory Box', 'sub': 'Velvet jewellery box & satin ribbon'},
    {'id': 'Festive Gold Wrap', 'title': 'Festive Gold Wrap', 'sub': 'Gold-accent festive sleeve & box'},
]

DEFAULT_GIFT_CATEGORIES = [
    {
        'id': 'Romantic',
        'cards': [
            'Hey! To the person who means the world to me. Thank you for supporting me through the ups and downs of life. I cherish every moment spent with you. You are a gem!',
            "Hey! I choose you. And I'll choose you over and over and over. Without pause, without a doubt, in a heartbeat. I'll keep choosing you.",
        ],
    },
    {
        'id': 'Birthday',
        'cards': [
            'Wishing you a sparkling birthday filled with love, laughter, and timeless memories that shine as bright as this piece.',
            'Happy Birthday! May every year ahead bring you joy, brilliance, and every little happiness you deserve.',
        ],
    },
    {
        'id': 'Anniversary',
        'cards': [
            'Happy Anniversary! Here is to all our shared memories and many more shining years together.',
            'Another year of love, warmth, and choosing each other every single day. Thank you for being my forever.',
        ],
    },
    {
        'id': 'Congratulations',
        'cards': [
            'So proud of everything you have achieved! Keep shining bright on this wonderful milestone.',
            'Warmest congratulations! Celebrating your success with something timeless to mark the moment.',
        ],
    },
]

DEFAULT_STOREFRONT_CONFIG = {
    'cod_enabled': True,
    'cod_limit': 50000,
    'return_days': 15,
    'announcement_active': False,
    'announcement_text': '',
    'announcement_link': '/jewellery',
    'store_info': {
        'name': 'Kalashwet',
        'phone': '+91 96874 54361',
        'whatsapp': '919687454361',
        'email': 'sales@kalashwet.com',
        'hours': 'Monday to Saturday, 10:30 am – 7:00 pm',
        'address': ['B-436, Diamond Village, Jadakhadi', 'Mahidharpura, Surat 395006', 'Gujarat, India'],
    },
    'gift_wraps': DEFAULT_GIFT_WRAPS,
    'gift_categories': DEFAULT_GIFT_CATEGORIES,
}


def get_storefront_config() -> dict:
    """Return dynamic storefront policies, contact info, promo bar & gift templates."""
    from core.models import ERPSettings
    row = ERPSettings.objects.filter(key='storefront_config').first()
    raw = dict(row.data) if (row and isinstance(row.data, dict)) else {}
    info_raw = raw.get('store_info') if isinstance(raw.get('store_info'), dict) else {}
    addr = info_raw.get('address') if isinstance(info_raw.get('address'), list) else DEFAULT_STOREFRONT_CONFIG['store_info']['address']
    addr_clean = [str(line).strip() for line in addr if str(line).strip()] or list(DEFAULT_STOREFRONT_CONFIG['store_info']['address'])
    wraps = raw.get('gift_wraps') if isinstance(raw.get('gift_wraps'), list) and raw.get('gift_wraps') else DEFAULT_GIFT_WRAPS
    cats = raw.get('gift_categories') if isinstance(raw.get('gift_categories'), list) and raw.get('gift_categories') else DEFAULT_GIFT_CATEGORIES
    return {
        'cod_enabled': bool(raw.get('cod_enabled', DEFAULT_STOREFRONT_CONFIG['cod_enabled'])),
        'cod_limit': max(0, int(raw.get('cod_limit', DEFAULT_STOREFRONT_CONFIG['cod_limit']) or 0)),
        'return_days': max(0, int(raw.get('return_days', DEFAULT_STOREFRONT_CONFIG['return_days']) or 0)),
        'announcement_active': bool(raw.get('announcement_active', False)),
        'announcement_text': str(raw.get('announcement_text') or '').strip()[:240],
        'announcement_link': str(raw.get('announcement_link') or '/jewellery').strip()[:300],
        'store_info': {
            'name': str(info_raw.get('name') or DEFAULT_STOREFRONT_CONFIG['store_info']['name']).strip(),
            'phone': str(info_raw.get('phone') or DEFAULT_STOREFRONT_CONFIG['store_info']['phone']).strip(),
            'whatsapp': re.sub(r'\D', '', str(info_raw.get('whatsapp') or DEFAULT_STOREFRONT_CONFIG['store_info']['whatsapp'])) or '919687454361',
            'email': str(info_raw.get('email') or DEFAULT_STOREFRONT_CONFIG['store_info']['email']).strip(),
            'hours': str(info_raw.get('hours') or DEFAULT_STOREFRONT_CONFIG['store_info']['hours']).strip(),
            'address': addr_clean,
        },
        'gift_wraps': wraps,
        'gift_categories': cats,
    }


def save_storefront_config(updates: dict) -> dict:
    """Merge validated storefront settings updates into ERPSettings."""
    from core.models import ERPSettings
    current = get_storefront_config()
    if 'cod_enabled' in updates:
        current['cod_enabled'] = bool(updates['cod_enabled'])
    if 'cod_limit' in updates:
        current['cod_limit'] = max(0, int(updates['cod_limit']))
    if 'return_days' in updates:
        current['return_days'] = max(0, int(updates['return_days']))
    if 'announcement_active' in updates:
        current['announcement_active'] = bool(updates['announcement_active'])
    if 'announcement_text' in updates:
        current['announcement_text'] = str(updates['announcement_text'] or '').strip()[:240]
    if 'announcement_link' in updates:
        current['announcement_link'] = str(updates['announcement_link'] or '/jewellery').strip()[:300]
    if isinstance(updates.get('store_info'), dict):
        si = updates['store_info']
        addr = si.get('address') if isinstance(si.get('address'), list) else current['store_info']['address']
        current['store_info'] = {
            'name': str(si.get('name') or current['store_info']['name']).strip()[:120],
            'phone': str(si.get('phone') or current['store_info']['phone']).strip()[:40],
            'whatsapp': re.sub(r'\D', '', str(si.get('whatsapp') or current['store_info']['whatsapp']))[:20] or '919687454361',
            'email': str(si.get('email') or current['store_info']['email']).strip()[:120],
            'hours': str(si.get('hours') or current['store_info']['hours']).strip()[:160],
            'address': [str(line).strip() for line in addr if str(line).strip()][:6] or current['store_info']['address'],
        }
    if isinstance(updates.get('gift_wraps'), list):
        cleaned_wraps = []
        for w in updates['gift_wraps']:
            if not isinstance(w, dict):
                continue
            title = str(w.get('title') or w.get('id') or '').strip()[:60]
            if not title:
                continue
            cleaned_wraps.append({'id': title, 'title': title, 'sub': str(w.get('sub') or '').strip()[:120]})
        if cleaned_wraps:
            current['gift_wraps'] = cleaned_wraps
    if isinstance(updates.get('gift_categories'), list):
        cleaned_cats = []
        for c in updates['gift_categories']:
            if not isinstance(c, dict):
                continue
            cid = str(c.get('id') or '').strip()[:40]
            cards = [str(x).strip()[:248] for x in (c.get('cards') or []) if str(x).strip()]
            if cid and cards:
                cleaned_cats.append({'id': cid, 'cards': cards})
        if cleaned_cats:
            current['gift_categories'] = cleaned_cats

    row, _ = ERPSettings.objects.get_or_create(key='storefront_config', defaults={'data': current})
    row.data = current
    row.save(update_fields=['data', 'updated_at'])
    return get_storefront_config()


def get_making_settings() -> dict:
    """Return central storefront making config plus optional per-product / per-variant overrides."""
    memo = _rate_memo.get()
    if memo is not None and '__making__' in memo:
        return memo['__making__']
    from core.models import ERPSettings

    row = ERPSettings.objects.filter(key='storefront_making').first()
    raw = dict(row.data) if (row and isinstance(row.data, dict)) else {}
    mode = str(raw.get('mode') or 'percentage').lower()
    if mode not in ('percentage', 'per_gram'):
        mode = 'percentage'
    try:
        rate = max(Decimal('0'), Decimal(str(raw.get('rate', 15))))
    except (InvalidOperation, TypeError, ValueError):
        rate = Decimal('15')
    config = {
        'mode': mode,
        'rate': float(rate),
        'product_overrides': dict(raw.get('product_overrides') or {}),
        'variant_overrides': dict(raw.get('variant_overrides') or {}),
    }
    if memo is not None:
        memo['__making__'] = config
    return config


def save_making_settings(updater) -> dict:
    """Persist updated storefront making settings and clear the request memo."""
    from core.models import ERPSettings

    row, _ = ERPSettings.objects.get_or_create(
        key='storefront_making',
        defaults={'data': {'mode': 'percentage', 'rate': 15.0, 'product_overrides': {}, 'variant_overrides': {}}},
    )
    data = dict(row.data or {})
    data.setdefault('mode', 'percentage')
    data.setdefault('rate', 15.0)
    data['product_overrides'] = dict(data.get('product_overrides') or {})
    data['variant_overrides'] = dict(data.get('variant_overrides') or {})
    updater(data)
    row.data = data
    row.save(update_fields=['data', 'updated_at'])
    memo = _rate_memo.get()
    if memo is not None:
        memo.pop('__making__', None)
    return get_making_settings()


def evaluate_coupon(code: str, subtotal) -> tuple[object, int]:
    """Validate a live coupon and compute its discount from the server subtotal."""
    from .models import Coupon
    normalized_code = str(code or '').strip().upper()
    coupon = Coupon.objects.filter(code=normalized_code, is_active=True).first()
    if not coupon:
        raise ValueError('This coupon is invalid or inactive.')
    try:
        amount = Decimal(str(subtotal))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError('Could not calculate this coupon for the order.')
    if amount < Decimal(coupon.minimum_order):
        raise ValueError(f'This coupon requires a minimum order of ₹{coupon.minimum_order:.0f}.')
    value = Decimal(coupon.value)
    discount = amount * value / Decimal('100') if coupon.discount_type == Coupon.DiscountType.PERCENTAGE else value
    if coupon.maximum_discount is not None:
        discount = min(discount, Decimal(coupon.maximum_discount))
    discount = min(discount, amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    if discount <= 0:
        raise ValueError('This coupon does not apply to this order.')
    return coupon, int(discount)


# Diamond types a customer can pick on a piece set with diamonds. The rate per
# carat comes from the ERP rates (CZ is kept in extra_rates['czPerCarat']).
DIAMOND_TYPES = [
    ('cz', 'CZ'),
    ('moissanite', 'Moissanite'),
    ('lab_grown', 'Lab-grown Diamond'),
    ('natural', 'Natural Diamond'),
]
DIAMOND_TYPE_KEYS = {key for key, _ in DIAMOND_TYPES}
DEFAULT_CZ_RATE = Decimal('100')


def stone_diamond_type(stone_type):
    """Which diamond type a stone is, or None for a colour stone (ruby, emerald...)."""
    text = (stone_type or '').lower()
    if 'moissanite' in text:
        return 'moissanite'
    if 'zirconia' in text or re.search(r'\bcz\b', text):
        return 'cz'
    if 'lab' in text or 'cvd' in text or 'hpht' in text:
        return 'lab_grown'
    if 'diamond' in text:
        return 'natural'
    return None


# Not sold on the website (they stay in the ERP): 925 silver versions and CZ stones.
WEB_HIDDEN_METALS = {'silver'}
WEB_HIDDEN_DIAMOND_TYPES = {'cz'}
WEB_DIAMOND_TYPES = [(key, label) for key, label in DIAMOND_TYPES if key not in WEB_HIDDEN_DIAMOND_TYPES]


def web_variant_ok(variant):
    return variant.metal not in WEB_HIDDEN_METALS


def product_diamond_type(product):
    """The type the product's diamonds are recorded as, or None when it has no diamonds."""
    for stone in product.stones.all():
        kind = stone_diamond_type(stone.stone_type)
        if kind and Decimal(str(stone.carat or 0)) > 0:
            return kind
    return None


def diamond_rates():
    """Rupees per carat for each diamond type, from the ERP rates."""
    memo = _rate_memo.get()
    if memo is not None and '__diamond__' in memo:
        return memo['__diamond__']
    from core.models import LiveMetalRate

    record = LiveMetalRate.objects.filter(key='default').first()
    extra = (record.extra_rates or {}) if record else {}
    try:
        cz = Decimal(str(extra.get('czPerCarat', DEFAULT_CZ_RATE)))
    except (InvalidOperation, TypeError, ValueError):
        cz = DEFAULT_CZ_RATE
    rates = {
        'cz': cz,
        'moissanite': Decimal(str(record.moissanite_per_carat)) if record else Decimal('0'),
        'lab_grown': Decimal(str(record.lab_grown_per_carat)) if record else Decimal('15000'),
        'natural': Decimal(str(record.natural_diamond_per_carat)) if record else Decimal('72000'),
    }
    if memo is not None:  # inside a request: keep for the rest of it
        memo['__diamond__'] = rates
    return rates


def compute_variant_price(variant, diamond=None):
    """Computes exact rupee price and transparent breakup for a jewellery variant.

    diamond: 'cz' / 'moissanite' / 'lab_grown' / 'natural' re-prices the
    product's diamonds at that type's rate per carat (colour stones keep their
    price). None, or the type the diamonds are recorded as, uses the saved
    stone prices.
    """
    rate = get_metal_rate(variant.purity)
    net_weight = Decimal(str(variant.net_weight))
    metal_value = (rate * net_weight).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    making_cfg = get_making_settings()
    variant_override = making_cfg['variant_overrides'].get(str(variant.pk))
    product_id = getattr(variant, 'product_id', None)
    product_override = making_cfg['product_overrides'].get(str(product_id)) if product_id else None
    effective_making = variant_override or product_override or making_cfg

    making_mode = str(effective_making.get('mode') or 'percentage').lower()
    making_rate = Decimal(str(effective_making.get('rate', 15)))
    if making_mode == 'per_gram':
        making_charges = (net_weight * making_rate).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    else:
        making_charges = (metal_value * (making_rate / Decimal('100'))).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    # Stone value
    stone_val = Decimal('0')
    if hasattr(variant, 'product') and hasattr(variant.product, 'stones'):
        stones = list(variant.product.stones.all())
        if diamond in DIAMOND_TYPE_KEYS and diamond != product_diamond_type(variant.product):
            rate_per_ct = diamond_rates()[diamond]
        else:
            rate_per_ct = None
        factor = Decimal(str(getattr(variant, 'stone_factor', 1) or 1))
        for s in stones:
            if rate_per_ct is not None and stone_diamond_type(s.stone_type):
                stone_val += (Decimal(str(s.carat or 0)) * factor * rate_per_ct).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            elif factor == 1:
                stone_val += Decimal(str(s.price))
            else:
                stone_val += (Decimal(str(s.price)) * factor).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    discount = Decimal(str(getattr(variant, 'discount', 0)))

    taxable = metal_value + making_charges + stone_val - discount
    gst = (taxable * GST_RATE).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    total = int(taxable + gst)

    taxable_mrp = metal_value + making_charges + stone_val
    gst_mrp = (taxable_mrp * GST_RATE).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    mrp = int(taxable_mrp + gst_mrp)

    breakup = {
        'metal_rate_per_gram': int(rate),
        'net_weight': float(net_weight),
        'metal_value': int(metal_value),
        'making_charges': int(making_charges),
        'stone_value': int(stone_val),
        'discount': int(discount),
        'gst_percent': 3,
        'gst': int(gst),
        'total': total,
    }

    return total, mrp, breakup
