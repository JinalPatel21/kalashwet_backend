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


def compute_variant_price(variant):
    """Computes exact rupee price and transparent breakup for a jewellery variant."""
    rate = get_metal_rate(variant.purity)
    net_weight = Decimal(str(variant.net_weight))
    metal_value = (rate * net_weight).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    making_pct = Decimal(str(getattr(variant, 'making_pct', 15.0))) / Decimal('100')
    making_charges = (metal_value * making_pct).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    # Stone value
    stone_val = Decimal('0')
    if hasattr(variant, 'product') and hasattr(variant.product, 'stones'):
        for s in variant.product.stones.all():
            stone_val += Decimal(str(s.price))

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
