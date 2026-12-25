import requests
from decimal import Decimal
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from catalog.models import Variant
from core.services.sequences import next_order_number
from pricing.services import DIAMOND_TYPES, WEB_DIAMOND_TYPES, WEB_HIDDEN_METALS, compute_variant_price, evaluate_coupon, get_shipping_fee, product_diamond_type
from .models import Order
from .notifications import send_order_email
from .serializer import OrderSerializer


class OrderListCreateView(APIView):
    permission_classes = [IsAuthenticated]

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

        payment_method = data.get('payment_method', 'razorpay')
        if payment_method not in ('razorpay', 'cod'):
            return Response({'payment_method': ['Unsupported payment method.']}, status=status.HTTP_400_BAD_REQUEST)
        coupon_code = str(data.get('coupon_code', '')).strip().upper()

        # Re-price on the server from variant ids; NEVER trust client prices
        order_items = []
        subtotal = 0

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

            order_items.append({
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
            })

        discount = 0
        applied_coupon = ''
        if coupon_code:
            try:
                coupon, discount = evaluate_coupon(coupon_code, subtotal)
                applied_coupon = coupon.code
            except ValueError as exc:
                return Response({'coupon_code': [str(exc)]}, status=status.HTTP_400_BAD_REQUEST)

        shipping = get_shipping_fee()
        total = subtotal - discount + shipping

        # Reject COD above 50,000 INR
        if payment_method == 'cod' and total > 50000:
            return Response({'detail': 'Cash on Delivery is only available for orders up to ₹50,000.'}, status=status.HTTP_400_BAD_REQUEST)

        order_status = Order.Status.CONFIRMED if payment_method == 'cod' else Order.Status.PENDING_PAYMENT
        order_number = next_order_number()
        razorpay_order_id = ''
        if payment_method == 'razorpay':
            if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
                return Response({'detail': 'Online payments are not configured.'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            try:
                gateway_response = requests.post(
                    'https://api.razorpay.com/v1/orders',
                    auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                    json={
                        'amount': int(total * 100),
                        'currency': 'INR',
                        'receipt': order_number,
                    },
                    timeout=10,
                )
                gateway_response.raise_for_status()
                razorpay_order_id = gateway_response.json()['id']
            except (requests.RequestException, KeyError, ValueError):
                return Response({'detail': 'Could not start online payment. Please try again.'}, status=status.HTTP_502_BAD_GATEWAY)

        order = Order.objects.create(
            user=request.user,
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
                'changed_by': request.user.name or request.user.email or 'Customer',
            }],
        )
        send_order_email(order, event='placed')

        res_data = OrderSerializer(order).data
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
    permission_classes = [IsAuthenticated]
    serializer_class = OrderSerializer

    def get_queryset(self):
        user = self.request.user
        if user.is_staff:
            return Order.objects.all()
        return Order.objects.filter(user=user)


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


from .erp_views import ERPOrdersView, JobCardsView, JobCardStageView, UploadImageView  # noqa: F401
