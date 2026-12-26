import logging
import requests
from decimal import Decimal
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from catalog.models import Variant
from core.services.sequences import next_order_number
from pricing.services import DIAMOND_TYPES, WEB_DIAMOND_TYPES, WEB_HIDDEN_METALS, compute_variant_price, evaluate_coupon, get_gift_wrap_fee, get_shipping_fee, get_storefront_config, product_diamond_type
from user.phones import phone_lookup_values
from .models import Order
from .notifications import send_order_email
from .serializer import OrderSerializer

logger = logging.getLogger(__name__)
GUEST_ORDER_SALT = 'kalashwet-guest-order'
GUEST_TOKEN_MAX_AGE = 60 * 60 * 24 * 7


def make_guest_order_token(order_id) -> str:
    return signing.TimestampSigner(salt=GUEST_ORDER_SALT).sign(str(order_id))


def verify_guest_order_token(token: str, order_id) -> bool:
    if not token:
        return False
    try:
        unsigned = signing.TimestampSigner(salt=GUEST_ORDER_SALT).unsign(token, max_age=GUEST_TOKEN_MAX_AGE)
        return str(unsigned) == str(order_id)
    except signing.BadSignature:
        return False


class OrderListCreateView(APIView):
    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'POST' else [IsAuthenticated()]

    def get(self, request):
        orders = Order.objects.filter(user=request.user).order_by('-created_at')
        return Response(OrderSerializer(orders, many=True).data)

    def post(self, request):
        data = request.data
        items_payload = data.get('items', [])
        if not items_payload or not isinstance(items_payload, list):
            return Response({'items': ['At least one item is required.']}, status=status.HTTP_400_BAD_REQUEST)

        shipping_address = data.get('shipping_address')
        if not shipping_address or not isinstance(shipping_address, dict):
            return Response({'shipping_address': ['A valid shipping address is required.']}, status=status.HTTP_400_BAD_REQUEST)
        shipping_address = dict(shipping_address)
        guest_email = str(data.get('guest_email') or shipping_address.get('email') or '').strip()
        is_authenticated = bool(request.user and request.user.is_authenticated)
        if not is_authenticated and not guest_email and not str(shipping_address.get('phone') or '').strip():
            return Response({'detail': 'Enter an email or mobile number for order updates.'}, status=status.HTTP_400_BAD_REQUEST)
        if guest_email:
            shipping_address['email'] = guest_email
        order_note = str(data.get('note') or shipping_address.get('note') or '').strip()[:500]
        if order_note:
            shipping_address['note'] = order_note
        else:
            shipping_address.pop('note', None)
        customer_gstin = str(data.get('gstin') or shipping_address.get('gstin') or '').strip().upper()[:20]
        if customer_gstin:
            shipping_address['gstin'] = customer_gstin
        else:
            shipping_address.pop('gstin', None)
        raw_gift = data.get('gift') or shipping_address.get('gift')
        shipping_address.pop('gift', None)

        payment_method = data.get('payment_method', 'razorpay')
        if payment_method not in ('razorpay', 'cod'):
            return Response({'payment_method': ['Unsupported payment method.']}, status=status.HTTP_400_BAD_REQUEST)
        coupon_code = str(data.get('coupon_code', '')).strip().upper()

        # Re-price on the server from variant ids; NEVER trust client prices
        order_items = []
        subtotal = 0
        unit_gift_fee = int(get_gift_wrap_fee())
        gift_fee = 0
        gift_pieces_count = 0
        any_hide_price = False

        for item in items_payload:
            if not isinstance(item, dict):
                return Response({'items': ['Each item must be an object.']}, status=status.HTTP_400_BAD_REQUEST)
            variant_id = str(item.get('variant_id', '')).strip()
            try:
                quantity = max(1, min(5, int(item.get('quantity', 1))))
            except (TypeError, ValueError):
                return Response({'items': ['Quantity must be a whole number.']}, status=status.HTTP_400_BAD_REQUEST)

            variant = Variant.objects.filter(pk=variant_id).first() if variant_id.isdigit() else None
            if not variant or not variant.product.is_active or variant.metal in WEB_HIDDEN_METALS:
                return Response({'detail': f'Item {variant_id} is no longer available.'}, status=status.HTTP_400_BAD_REQUEST)

            if not variant.in_stock:
                return Response({'detail': f'Variant {variant.sku} is out of stock.'}, status=status.HTTP_400_BAD_REQUEST)

            # Diamond type picked on the product page (CZ, moissanite, lab-grown,
            # natural); only for pieces set with diamonds.
            diamond = str(item.get('diamond') or '').strip() or None
            default_diamond = product_diamond_type(variant.product)
            if diamond and (not default_diamond or diamond not in dict(WEB_DIAMOND_TYPES)):
                return Response({'items': [f'Diamond type "{diamond}" is not available for {variant.product.name}.']},
                                status=status.HTTP_400_BAD_REQUEST)
            line_diamond = diamond or default_diamond
            price, _, _ = compute_variant_price(variant, line_diamond)
            subtotal += price * quantity

            # Gold can be ordered in yellow, rose or white at the same price
            # (price follows purity), so keep the customer's chosen colour.
            gold_colours = {'gold', 'rose_gold', 'white_gold'}
            chosen_metal = str(item.get('metal') or '').strip()
            line_metal = chosen_metal if chosen_metal in gold_colours and variant.metal in gold_colours else variant.metal

            product = variant.product
            gallery = product.gallery.exclude(image='')
            gallery_image = gallery.filter(metal=line_metal).first() or gallery.filter(metal='').first() or gallery.first()
            images = product.images if isinstance(product.images, list) and product.images else []
            order_image = gallery_image.image.url if gallery_image else (images[0] if images else None)
            if order_image and not order_image.startswith(('http://', 'https://')):
                order_image = request.build_absolute_uri(order_image)

            raw_item_gift = item.get('gift')
            item_gift = None
            if isinstance(raw_item_gift, dict) and raw_item_gift.get('is_gift'):
                item_gift_fee = unit_gift_fee * quantity
                gift_fee += item_gift_fee
                gift_pieces_count += quantity
                item_gift = {
                    'is_gift': True,
                    'fee': item_gift_fee,
                    'wrap': str(raw_item_gift.get('wrap') or 'Signature Ivory Box').strip()[:60],
                    'recipient_name': str(raw_item_gift.get('recipient_name') or '').strip()[:100],
                    'sender_name': str(raw_item_gift.get('sender_name') or '').strip()[:100],
                    'message': str(raw_item_gift.get('message') or '').strip()[:300],
                    'hide_price': bool(raw_item_gift.get('hide_price', True)),
                }
                any_hide_price = any_hide_price or item_gift['hide_price']

            entry = {
                'variant_id': str(variant.pk),
                'product_slug': product.slug,
                'category': product.category.slug,
                'name': product.name,
                'image': order_image,
                'metal': line_metal,
                'purity': variant.purity,
                'size': variant.size,
                'diamond': line_diamond,
                'diamond_label': dict(DIAMOND_TYPES).get(line_diamond, '') if line_diamond else '',
                'unit_price': price,
                'quantity': quantity,
            }
            if item_gift:
                entry['gift'] = item_gift
            order_items.append(entry)

        if gift_pieces_count > 0:
            wrapped_items = [it['gift'] for it in order_items if isinstance(it.get('gift'), dict)]
            first_gift = wrapped_items[0]
            shipping_address['gift'] = {
                'is_gift': True,
                'per_item': True,
                'items_count': gift_pieces_count,
                'fee': gift_fee,
                'wrap': ', '.join(dict.fromkeys(g['wrap'] for g in wrapped_items if g.get('wrap'))) or 'Signature Ivory Box',
                'recipient_name': first_gift['recipient_name'] if len(wrapped_items) == 1 else '',
                'sender_name': first_gift['sender_name'] if len(wrapped_items) == 1 else '',
                'message': first_gift['message'] if len(wrapped_items) == 1 else '',
                'hide_price': any_hide_price,
            }
        elif isinstance(raw_gift, dict) and raw_gift.get('is_gift'):
            gift_fee = unit_gift_fee
            shipping_address['gift'] = {
                'is_gift': True,
                'fee': gift_fee,
                'wrap': str(raw_gift.get('wrap') or 'Signature Ivory Box').strip()[:60],
                'recipient_name': str(raw_gift.get('recipient_name') or '').strip()[:100],
                'sender_name': str(raw_gift.get('sender_name') or '').strip()[:100],
                'message': str(raw_gift.get('message') or '').strip()[:300],
                'hide_price': bool(raw_gift.get('hide_price', True)),
            }

        discount = 0
        applied_coupon = ''
        if coupon_code:
            try:
                coupon, discount = evaluate_coupon(coupon_code, subtotal)
                applied_coupon = coupon.code
            except ValueError as exc:
                return Response({'coupon_code': [str(exc)]}, status=status.HTTP_400_BAD_REQUEST)

        shipping = get_shipping_fee()
        total = subtotal - discount + shipping + gift_fee

        # Enforce admin-managed Cash on Delivery rules
        store_cfg = get_storefront_config()
        if payment_method == 'cod':
            if not store_cfg.get('cod_enabled', True):
                return Response({'detail': 'Cash on Delivery is currently disabled. Please pay online.'}, status=status.HTTP_400_BAD_REQUEST)
            cod_limit = int(store_cfg.get('cod_limit', 50000) or 0)
            if cod_limit > 0 and total > cod_limit:
                return Response({'detail': f'Cash on Delivery is only available for orders up to ₹{cod_limit:,}.'}, status=status.HTTP_400_BAD_REQUEST)

        order_status = Order.Status.CONFIRMED if payment_method == 'cod' else Order.Status.PENDING_PAYMENT
        order_number = next_order_number()
        razorpay_order_id = ''
        if payment_method == 'razorpay':
            if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
                return Response({'detail': 'Online payments are not configured.'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            try:
                amount_paise = int((Decimal(total) * 100).to_integral_value())
                gateway_response = requests.post(
                    'https://api.razorpay.com/v1/orders',
                    auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                    json={
                        'amount': amount_paise,
                        'currency': 'INR',
                        'receipt': order_number,
                        'notes': {'order_number': order_number},
                    },
                    timeout=10,
                )
                if gateway_response.status_code >= 400:
                    err_body = gateway_response.text
                    logger.warning(
                        'Razorpay order creation failed for %s (amount=%s paise, status=%s): %s',
                        order_number, amount_paise, gateway_response.status_code, err_body,
                    )
                    try:
                        desc = str((gateway_response.json().get('error') or {}).get('description') or '').strip()
                    except ValueError:
                        desc = ''
                    if gateway_response.status_code == 400:
                        if 'maximum' in desc.lower() or 'exceeds' in desc.lower():
                            msg = 'This order amount exceeds the online payment gateway limit. Please contact us for bank transfer or split payment.'
                        elif settings.DEBUG and desc:
                            msg = f'Could not start online payment: {desc}'
                        else:
                            msg = 'Could not start online payment for this order. Please contact support.'
                        return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)
                    return Response({'detail': 'Could not start online payment. Please try again.'}, status=status.HTTP_502_BAD_GATEWAY)
                razorpay_order_id = gateway_response.json()['id']
            except (requests.RequestException, KeyError, ValueError) as exc:
                logger.warning('Razorpay order creation failed for %s: %s', order_number, exc)
                return Response({'detail': 'Could not start online payment. Please try again.'}, status=status.HTTP_502_BAD_GATEWAY)

        actor_label = (
            (request.user.name or request.user.email or 'Customer')
            if is_authenticated
            else (shipping_address.get('full_name') or guest_email or 'Guest')
        )
        order = Order.objects.create(
            user=request.user if is_authenticated else None,
            number=order_number,
            status=order_status,
            source=Order.Source.ONLINE_STORE,
            items=order_items,
            subtotal=subtotal,
            discount=discount,
            coupon_code=applied_coupon,
            shipping=shipping,
            total=total,
            shipping_address=shipping_address,
            payment_method=payment_method,
            razorpay_order_id=razorpay_order_id,
            status_history=[{
                'status': order_status,
                'label': order_status.replace('_', ' ').title(),
                'changed_at': timezone.now().isoformat(),
                'changed_by': actor_label,
            }],
        )
        send_order_email(order, event='placed')

        res_data = OrderSerializer(order).data
        if not is_authenticated:
            res_data['guest_token'] = make_guest_order_token(order.pk)
        if razorpay_order_id:
            res_data['razorpay_order_id'] = razorpay_order_id
            res_data['razorpay_key_id'] = settings.RAZORPAY_KEY_ID

        return Response(res_data, status=status.HTTP_201_CREATED)


class CartQuoteView(APIView):
    """Current price and availability for cart lines.

    The storefront keeps the cart in the browser with the price seen when an
    item was added; gold rates move daily, so the cart re-quotes from here
    (the same pricing order creation uses) before showing totals.
    """
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'cart_quote'
    MAX_ITEMS = 50

    def post(self, request):
        raw_ids = request.data.get('variant_ids') if isinstance(request.data, dict) else None
        # Newer carts send lines with the chosen diamond type as well.
        raw_lines = request.data.get('lines') if isinstance(request.data, dict) else None
        if isinstance(raw_lines, list) and len(raw_lines) <= self.MAX_ITEMS:
            return Response({'items': self._quote_lines(raw_lines)})
        if not isinstance(raw_ids, list) or len(raw_ids) > self.MAX_ITEMS:
            return Response({'variant_ids': [f'Send a list of up to {self.MAX_ITEMS} variant ids.']},
                            status=status.HTTP_400_BAD_REQUEST)
        ids = {str(v).strip() for v in raw_ids if str(v).strip().isdigit()}
        variants = Variant.objects.select_related('product').filter(pk__in=ids)
        found = {}
        for variant in variants:
            price, _, _ = compute_variant_price(variant)
            found[str(variant.pk)] = {
                'variant_id': str(variant.pk),
                'unit_price': price,
                'in_stock': bool(variant.in_stock),
                'available': bool(variant.product.is_active),
            }
        items = [
            found.get(str(v).strip(), {'variant_id': str(v), 'unit_price': None, 'in_stock': False, 'available': False})
            for v in raw_ids
        ]
        return Response({'items': items})

    def _quote_lines(self, raw_lines):
        lines = [line for line in raw_lines if isinstance(line, dict)]
        ids = {str(line.get('variant_id', '')).strip() for line in lines}
        variants = {str(v.pk): v for v in Variant.objects.select_related('product').filter(pk__in=[i for i in ids if i.isdigit()])}
        items = []
        for line in lines:
            variant_id = str(line.get('variant_id', '')).strip()
            diamond = str(line.get('diamond') or '').strip() or None
            variant = variants.get(variant_id)
            if not variant:
                items.append({'variant_id': variant_id, 'diamond': diamond, 'unit_price': None, 'in_stock': False, 'available': False})
                continue
            default_diamond = product_diamond_type(variant.product)
            ok = variant.metal not in WEB_HIDDEN_METALS and (not diamond or (default_diamond and diamond in dict(WEB_DIAMOND_TYPES)))
            price = compute_variant_price(variant, diamond if ok else None)[0]
            items.append({
                'variant_id': variant_id,
                'diamond': diamond,
                'unit_price': price if ok else None,
                'in_stock': bool(variant.in_stock),
                'available': bool(variant.product.is_active) and bool(ok),
            })
        return items


class OrderDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    serializer_class = OrderSerializer

    def get_queryset(self):
        user = self.request.user
        if user and user.is_authenticated:
            if user.is_staff:
                return Order.objects.all()
            return Order.objects.filter(user=user)
        token = (self.request.query_params.get('token') or self.request.headers.get('X-Guest-Token') or '').strip()
        pk = self.kwargs.get('pk')
        if verify_guest_order_token(token, pk):
            return Order.objects.filter(pk=pk, user__isnull=True)
        return Order.objects.none()


class CancelOrderView(APIView):
    """Cancel the signed-in customer's order before fulfilment begins."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not str(pk).isdigit():
            return Response({'detail': 'Order not found.'}, status=status.HTTP_404_NOT_FOUND)
        pending = Order.objects.filter(
            pk=pk, user=request.user, status=Order.Status.PENDING_PAYMENT, payment_method='razorpay',
        ).exclude(razorpay_order_id='').first()
        if pending and settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET:
            # The customer may have paid without the confirmation reaching us
            # yet (tab closed, webhook delayed). Ask Razorpay before cancelling
            # so a paid order is never cancelled with the money kept.
            from payments.services import razorpay_order_has_payment
            has_payment = razorpay_order_has_payment(pending.razorpay_order_id)
            if has_payment is None:
                return Response({'detail': 'We could not confirm the payment status right now. Please try again in a few minutes.'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            if has_payment:
                return Response({'detail': 'A payment for this order is being processed, so it cannot be cancelled online. Please refresh shortly or contact support.'}, status=status.HTTP_409_CONFLICT)

        with transaction.atomic():
            order = Order.objects.select_for_update().filter(pk=pk, user=request.user).first()
            if not order:
                return Response({'detail': 'Order not found.'}, status=status.HTTP_404_NOT_FOUND)
            if order.status not in (Order.Status.PENDING_PAYMENT, Order.Status.CONFIRMED):
                return Response({'detail': 'This order can no longer be cancelled online because fulfilment has progressed.'}, status=status.HTTP_409_CONFLICT)
            if order.razorpay_payment_id:
                return Response({'detail': 'Payment has already been captured. Please contact support to request cancellation and a refund.'}, status=status.HTTP_409_CONFLICT)

            order.status = Order.Status.CANCELLED
            order.status_history = [*(order.status_history or []), {
                'status': Order.Status.CANCELLED,
                'label': 'Cancelled by customer',
                'changed_at': timezone.now().isoformat(),
                'changed_by': request.user.name or request.user.email or 'Customer',
            }]
            order.save(update_fields=['status', 'status_history', 'updated_at'])
            transaction.on_commit(lambda: send_order_email(order, event='status'))
        return Response(OrderSerializer(order).data)


class TrackOrderView(APIView):
    """POST /v1/orders/track/ - public order status lookup using order number + email/phone."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'public_lookup'

    def post(self, request):
        number = str(request.data.get('order_number') or '').strip().upper()
        contact = str(request.data.get('contact') or '').strip()
        if not number or not contact:
            return Response({'detail': 'Enter your order number and email or mobile number.'}, status=status.HTTP_400_BAD_REQUEST)

        order = Order.objects.select_related('user').filter(number__iexact=number).first()
        if not order:
            return Response({'detail': 'We could not find an order matching those details.'}, status=status.HTTP_404_NOT_FOUND)

        contact_lower = contact.lower()
        phone_variants = set(phone_lookup_values(contact))
        shipping = order.shipping_address or {}
        shipping_email = str(shipping.get('email') or '').strip().lower()
        shipping_phone_variants = set(phone_lookup_values(str(shipping.get('phone') or '')))
        user_email = (getattr(order.user, 'email', '') or '').strip().lower() if order.user_id else ''
        user_phone = (getattr(order.user, 'phone', '') or '').strip() if order.user_id else ''

        matched = (
            (user_email and contact_lower == user_email)
            or (shipping_email and contact_lower == shipping_email)
            or (user_phone and user_phone in phone_variants)
            or bool(phone_variants and shipping_phone_variants and (phone_variants & shipping_phone_variants))
        )
        if not matched:
            return Response({'detail': 'We could not find an order matching those details.'}, status=status.HTTP_404_NOT_FOUND)

        items = [
            {
                'name': item.get('name') or 'Jewellery item',
                'purity': item.get('purity') or '',
                'metal': item.get('metal') or '',
                'diamond_label': item.get('diamond_label') or '',
                'size': item.get('size') or None,
                'quantity': int(item.get('quantity') or 1),
            }
            for item in (order.items or [])
        ]
        return Response({
            'number': order.number,
            'status': order.status,
            'created_at': order.created_at,
            'payment_method': order.payment_method,
            'total': int(order.total),
            'city': shipping.get('city') or '',
            'state': shipping.get('state') or '',
            'tracking': shipping.get('tracking') or None,
            'status_history': order.status_history or [],
            'items': items,
        })


from .erp_views import ERPOrdersView, JobCardsView, JobCardStageView, UploadImageView  # noqa: F401
