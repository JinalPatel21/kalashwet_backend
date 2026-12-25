"""Keep website orders and ERP (manufacturing) orders in step.

Website → ERP: a confirmed website order appears on the ERP Orders board as a
"Booked" order (one ERP order per piece, so each can go to the workshop on its
own). Cancelling it on the website cancels the ERP order too.

ERP → website: when the ERP ships, delivers or cancels that order, the
customer's website order shows the same status.
"""
import logging
import re

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

WEB_SOURCE = 'WEBSITE'

# Website category → ERP category name.
_CATEGORY = {
    'rings': 'Ladies Ring', 'earrings': 'Earrings', 'pendants': 'Pendant', 'necklaces': 'Necklace',
    'bracelets': 'Bracelet', 'bangles': 'Bangle', 'mangalsutra': 'Mangalsutra', 'chains': 'Chain',
    'nose-pins': 'Nose Pin', 'nosepins': 'Nose Pin',
}
_METAL_COLOUR = {'gold': 'Yellow Gold', 'white_gold': 'White Gold', 'rose_gold': 'Rose Gold', 'platinum': 'Platinum'}

# ERP status → website status. ERP stages before shipping keep the website at "Confirmed".
_ERP_TO_WEB = {'SHIPPED': 'shipped', 'DELIVERED': 'delivered', 'CANCELLED': 'cancelled'}
# Once the ERP has reached one of these, a website cancel no longer undoes it.
_ERP_FINISHED = {'SHIPPED', 'DELIVERED', 'COMPLETED_INVOICED', 'CANCELLED'}


def _erp_number(web_number, index, count):
    return web_number if count == 1 else f'{web_number}-{index + 1}'


_CODE_IN_NAME = re.compile(r'\(([A-Za-z0-9#/\-]+)\)\s*$')


def _design_code(name):
    """Products are named like "0.85 ct Round Pendant (GPD-0041)": the code is in the brackets."""
    match = _CODE_IN_NAME.search(str(name or ''))
    return match.group(1) if match else ''


def _plain_name(name):
    return _CODE_IN_NAME.sub('', str(name or '')).strip()


def _piece_details(item):
    """Weights, diamond carats and design code for one ordered piece, from the catalogue."""
    from catalog.models import Variant

    details = {'gross': 0.0, 'net': 0.0, 'carats': 0.0, 'design': '', 'gender': ''}
    variant_id = str(item.get('variant_id') or '')
    variant = Variant.objects.select_related('product').prefetch_related('product__stones').filter(pk=variant_id).first() if variant_id.isdigit() else None
    if not variant:
        return details
    product = variant.product
    factor = float(variant.stone_factor or 1)
    details.update({
        'gross': float(variant.gross_weight or 0),
        'net': float(variant.net_weight or 0),
        'carats': round(sum(float(s.carat or 0) for s in product.stones.all()) * factor, 3),
        'design': _design_code(product.name) or variant.sku,
        'gender': product.gender,
    })
    return details


def _erp_rows(order):
    """The ERP order data for each piece of a website order."""
    address = order.shipping_address or {}
    items = [i for i in (order.items or []) if isinstance(i, dict)]
    count = len(items)
    paid_online = order.payment_method != 'cod' and order.status != 'pending_payment'
    order_total = float(order.total or 0)
    subtotal = float(order.subtotal or 0) or sum(float(i.get('unit_price') or 0) * int(i.get('quantity') or 1) for i in items) or 1.0
    full_address = ', '.join(str(p) for p in (address.get('line1'), address.get('line2'), address.get('city'),
                                              address.get('state'), address.get('pincode')) if p)
    customer_email = getattr(order.user, 'email', '') or ''
    rows = []
    for index, item in enumerate(items):
        piece = _piece_details(item)
        qty = int(item.get('quantity') or 1)
        line = float(item.get('unit_price') or 0) * qty
        # Each piece carries its share of shipping and discount, so the pieces add up to the order total.
        share = round(order_total * line / subtotal, 2) if count > 1 else order_total
        category = _CATEGORY.get(str(item.get('category') or '').lower(), 'Custom Atelier')
        if category == 'Ladies Ring' and piece['gender'] == 'men':
            category = 'Gents Ring'
        name = _plain_name(item.get('name')) or 'Website order'
        piece['design'] = piece['design'] or _design_code(item.get('name'))
        rows.append({
            'orderNumber': _erp_number(order.number, index, count),
            # An order the website already shipped or delivered enters the ERP at that stage.
            'status': {'shipped': 'SHIPPED', 'delivered': 'DELIVERED'}.get(order.status, 'BOOKED'),
            'date': timezone.localtime(order.created_at).date().isoformat(),
            'source': WEB_SOURCE,
            'channel': 'Website',
            'webOrderId': order.pk,
            'webOrderNumber': order.number,
            'webItemIndex': index,
            'webPaymentMethod': order.payment_method,
            'customer': {
                'name': address.get('full_name') or getattr(order.user, 'name', '') or 'Website customer',
                'phone': address.get('phone') or getattr(order.user, 'phone', '') or '',
                'email': customer_email,
                'city': address.get('city') or '',
                'address': full_address,
            },
            'title': f'{name}{f" × {qty}" if qty > 1 else ""}',
            'designNumber': piece['design'],
            'category': category,
            'image': item.get('image') or '',
            'referenceImage': item.get('image') or '',
            'purity': item.get('purity') or '18K',
            'specs': {
                'category': category,
                'purity': item.get('purity') or '18K',
                'color': _METAL_COLOUR.get(str(item.get('metal') or ''), ''),
                'ringSize': item.get('size') or '',
                'stonePreference': item.get('diamond_label') or item.get('diamond') or '',
                'grossWeightGrams': round(piece['gross'] * qty, 3),
                'netWeightGrams': round(piece['net'] * qty, 3),
                'diamondCarats': round(piece['carats'] * qty, 3),
                'quantity': qty,
            },
            'items': [item],
            'subtotal': line,
            'financials': {
                'totalAmount': share,
                # Paid online: the money is already in. Cash on delivery: all of it is still due.
                'advancePaid': share if paid_online else 0,
                **({'advancePaymentMode': 'Online (Razorpay)'} if paid_online else {}),
            },
            'notes': f'Website order {order.number}'
                     + (' · cash on delivery' if order.payment_method == 'cod' else ' · paid online')
                     + (f' · coupon {order.coupon_code}' if order.coupon_code else ''),
        })
    return rows


def sync_web_order(order):
    """Create the ERP orders for a confirmed website order, or pass on a website cancellation."""
    from .models import ManufacturingOrder
    from .utils import save_manufacturing_order

    if order.status == 'pending_payment':
        return []  # not paid yet: nothing to make
    existing = {
        m.order_number: m for m in ManufacturingOrder.objects.active().filter(metadata__webOrderId=order.pk)
    }
    synced = []
    for row in _erp_rows(order):
        current = existing.get(row['orderNumber'])
        if current is None:
            if order.status == 'cancelled':
                continue  # cancelled before the ERP ever saw it
            synced.append(save_manufacturing_order(row))
        elif order.status == 'cancelled' and str(current.status).upper() not in _ERP_FINISHED:
            current.status = 'CANCELLED'
            current.save(update_fields=['status', 'updated_at'])
            from .utils import sync_order_advance
            sync_order_advance(current)
            synced.append(current)
    return synced


def sync_erp_status_to_web(erp_order):
    """Show the ERP's shipped / delivered / cancelled status on the customer's website order."""
    from .models import Order

    meta = erp_order.metadata or {}
    if meta.get('source') != WEB_SOURCE or not meta.get('webOrderId') or not erp_order.is_active:
        return
    target = _ERP_TO_WEB.get(str(erp_order.status).upper())
    if not target:
        return
    order = Order.objects.filter(pk=meta['webOrderId']).first()
    if not order or order.status == target:
        return
    # A website order with several pieces moves on only when every piece has.
    siblings = [str(m.status).upper() for m in type(erp_order).objects.active().filter(metadata__webOrderId=order.pk)]
    if any(_ERP_TO_WEB.get(s) != target for s in siblings):
        return
    labels = {'shipped': 'Shipped', 'delivered': 'Delivered', 'cancelled': 'Cancelled by the store'}
    history = [*(order.status_history or []), {
        'status': target, 'label': labels[target], 'changed_at': timezone.now().isoformat(), 'changed_by': 'Kalashwet ERP',
    }]
    # update() rather than save(): the website order's own save would try to sync back to the ERP.
    Order.objects.filter(pk=order.pk).update(status=target, status_history=history, updated_at=timezone.now())
    order.status, order.status_history = target, history
    try:
        from .notifications import send_order_email
        transaction.on_commit(lambda: send_order_email(order, event='status'))
    except Exception:  # an email problem must never block the ERP
        logger.exception('Could not send the status email for website order %s', order.number)


def safe(fn, *args):
    """Run a sync step without ever breaking the save that triggered it."""
    try:
        with transaction.atomic():
            fn(*args)
    except Exception:
        logger.exception('Website / ERP order sync failed in %s', getattr(fn, '__name__', fn))


__all__ = ['sync_web_order', 'sync_erp_status_to_web', 'safe']
