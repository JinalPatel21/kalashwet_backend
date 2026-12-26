from rest_framework import generics
from rest_framework.permissions import AllowAny
from core.permissions import HasERPModuleAccess
from rest_framework.response import Response
from rest_framework.views import APIView
from decimal import Decimal, InvalidOperation
from .models import Coupon, MetalRate, StoreShippingSettings
from .serializer import MetalRateSerializer, StoreShippingSettingsSerializer
from .services import DEFAULT_RATES, evaluate_coupon, get_gift_wrap_fee, get_storefront_config, save_storefront_config, set_gift_wrap_fee


class MetalRateListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    queryset = MetalRate.objects.all()
    serializer_class = MetalRateSerializer
    pagination_class = None

    def list(self, request, *args, **kwargs):
        # If rates are not yet seeded in DB, seed them from defaults
        if not MetalRate.objects.exists():
            for purity, rate in DEFAULT_RATES.items():
                MetalRate.objects.get_or_create(purity=purity, defaults={'rate_per_gram': rate})
        queryset = self.get_queryset()
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)


class StoreShippingSettingsView(generics.GenericAPIView):
    erp_permission_key = 'STOREFRONT'
    serializer_class = StoreShippingSettingsSerializer

    def get_permissions(self):
        return [AllowAny()] if self.request.method == 'GET' else [HasERPModuleAccess()]

    def get_object(self):
        settings, _ = StoreShippingSettings.objects.get_or_create(key='default')
        return settings

    def get(self, request):
        from django.conf import settings as django_settings

        data = dict(self.get_serializer(self.get_object()).data)
        # The website hides card / UPI payment until Razorpay keys are set.
        data['online_payments'] = bool(django_settings.RAZORPAY_KEY_ID and django_settings.RAZORPAY_KEY_SECRET)
        data['gift_wrap_fee'] = int(get_gift_wrap_fee())
        data.update(get_storefront_config())
        return Response(data)

    def patch(self, request):
        instance = self.get_object()
        body = request.data if isinstance(request.data, dict) else {}
        gift_wrap_fee = None
        if 'gift_wrap_fee' in body:
            try:
                gift_wrap_fee = int(body.get('gift_wrap_fee'))
            except (TypeError, ValueError):
                return Response({'gift_wrap_fee': ['Enter a whole number in rupees (0 or higher).']}, status=400)
            if gift_wrap_fee < 0:
                return Response({'gift_wrap_fee': ['Gift wrap charge cannot be negative.']}, status=400)

        config_updates = {}
        for int_key, label in (('cod_limit', 'COD limit'), ('return_days', 'Return window days')):
            if int_key in body:
                try:
                    val = int(body.get(int_key))
                except (TypeError, ValueError):
                    return Response({int_key: [f'Enter a whole number for {label}.']}, status=400)
                if val < 0:
                    return Response({int_key: [f'{label} cannot be negative.']}, status=400)
                config_updates[int_key] = val
        for key in ('cod_enabled', 'announcement_active', 'announcement_text', 'announcement_link', 'store_info', 'gift_wraps', 'gift_categories'):
            if key in body:
                config_updates[key] = body[key]

        serializer = self.get_serializer(instance, data=body, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()

        if gift_wrap_fee is not None:
            set_gift_wrap_fee(gift_wrap_fee)
        if config_updates:
            save_storefront_config(config_updates)

        data = dict(serializer.data)
        data['gift_wrap_fee'] = int(get_gift_wrap_fee())
        data.update(get_storefront_config())
        return Response(data)


class CouponValidationView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        code = str(request.data.get('code', '')).strip()
        if not code:
            return Response({'detail': 'Enter a coupon code.'}, status=400)
        try:
            subtotal = Decimal(str(request.data.get('subtotal', '')))
        except (InvalidOperation, TypeError, ValueError):
            return Response({'detail': 'Enter a valid order subtotal.'}, status=400)
        if not subtotal.is_finite() or subtotal < 0:
            return Response({'detail': 'Enter a valid order subtotal.'}, status=400)
        try:
            coupon, discount = evaluate_coupon(code, subtotal)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=400)
        return Response({'coupon_code': coupon.code, 'discount': discount, 'message': f'Coupon {coupon.code} applied.'})


class CouponListView(APIView):
    """GET /v1/coupons/ - active storefront offers shown on Checkout."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        coupons = Coupon.objects.filter(is_active=True).order_by('minimum_order', 'code')
        return Response([
            {
                'code': c.code,
                'discount_type': c.discount_type,
                'value': int(c.value) if c.value == int(c.value) else float(c.value),
                'minimum_order': int(c.minimum_order),
                'maximum_discount': int(c.maximum_discount) if c.maximum_discount is not None else None,
            }
            for c in coupons
        ])
