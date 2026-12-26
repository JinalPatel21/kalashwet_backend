from decimal import Decimal
from django.urls import include, path
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from core.permissions import HasERPModuleAccess
from rest_framework.response import Response
from rest_framework.routers import DefaultRouter
from rest_framework.views import APIView
from django.db.models import Q, Sum
from django.utils import timezone
from .models import instagram_embed_url
from .models import (
    BrandDifference, Category, Collection, DiamondCut, FeaturedProduct,
    FounderProfile, GiftGuide, HomeBanner, HomeBudget, HomeOccasion, HomePromise, HomeSection, InstagramPost, InstagramProfile,
    JewelleryVideo, LatestInsight, NavigationFeature, Product, ProductMedia,
    InventoryMovement, InventoryStock, NewsletterSubscriber, Review, Stone, StoreFAQ, Variant,
)
from orders.models import Order
from orders.serializer import OrderSerializer
from orders.notifications import send_order_email
from core.services.sequences import next_order_number
from pricing.models import Coupon, MetalRate
from pricing.services import compute_variant_price, get_making_settings, get_shipping_fee, save_making_settings
from user.models import User


# Storefront admin endpoints (the kalashwet_admin panel). Every staff login
# has is_staff, so IsAdminUser would open customer orders, coupons and stock
# to all ERP staff; each view instead requires an ERP module permission.
class AdminModelViewSet(viewsets.ModelViewSet):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'STOREFRONT'
    parser_classes = [JSONParser, MultiPartParser, FormParser]


def register_model(router, route, model, label=None):
    meta = type('Meta', (), {
        'model': model,
        'fields': '__all__',
        'read_only_fields': ('id', 'created_at', 'updated_at'),
    })
    serializer = type(f'{model.__name__}AdminSerializer', (serializers.ModelSerializer,), {'Meta': meta})
    viewset = type(
        f'{model.__name__}AdminViewSet',
        (AdminModelViewSet,),
        {'queryset': model.objects.all(), 'serializer_class': serializer},
    )
    router.register(route, viewset, basename=label or route.replace('/', '-'))


router = DefaultRouter()
register_model(router, 'categories', Category)
register_model(router, 'collections', Collection)
register_model(router, 'products', Product)


class ReviewAdminSerializer(serializers.ModelSerializer):
    """Staff see who wrote a review and can hide it; they don't rewrite it."""
    product_name = serializers.CharField(source='product.name', read_only=True)
    product_slug = serializers.CharField(source='product.slug', read_only=True)
    customer = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at', 'product', 'user', 'rating', 'title', 'body', 'is_verified_buyer')

    def get_customer(self, obj):
        return (obj.user.name if obj.user else '') or obj.user.email or obj.user.phone or str(obj.user_id)

    def get_name(self, obj):
        return f"{'★' * obj.rating}{'☆' * (5 - obj.rating)} {obj.product.name}"


class ReviewAdminViewSet(AdminModelViewSet):
    queryset = Review.objects.select_related('product', 'user').all()
    serializer_class = ReviewAdminSerializer
    http_method_names = ['get', 'patch', 'put', 'delete', 'head', 'options']


router.register('reviews', ReviewAdminViewSet, basename='admin-reviews')
register_model(router, 'newsletter-subscribers', NewsletterSubscriber)


class ProductMediaAdminSerializer(serializers.ModelSerializer):
    """A gallery photo or video, optionally for one metal colour only."""

    class Meta:
        model = ProductMedia
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate(self, attrs):
        image = attrs.get('image', getattr(self.instance, 'image', None))
        video = attrs.get('video', getattr(self.instance, 'video', None))
        if not image and not video:
            raise serializers.ValidationError({'image': 'Upload a photo or a video.'})
        if video:
            attrs['kind'] = ProductMedia.Kind.VIDEO
        return attrs


class ProductMediaAdminViewSet(AdminModelViewSet):
    queryset = ProductMedia.objects.all()
    serializer_class = ProductMediaAdminSerializer


router.register('product-images', ProductMediaAdminViewSet, basename='product-images')


class VariantAdminSerializer(serializers.ModelSerializer):
    making_pct = serializers.DecimalField(max_digits=7, decimal_places=2, required=False, allow_null=True)
    making_mode = serializers.ChoiceField(choices=['percentage', 'per_gram'], required=False, allow_null=True)

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            data = data.copy()
        elif isinstance(data, dict):
            data = dict(data)
        if isinstance(data, dict):
            if data.get('making_pct') == '':
                data['making_pct'] = None
            if data.get('making_mode') == '':
                data['making_mode'] = None
        return super().to_internal_value(data)

    class Meta:
        model = Variant
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at')

    def to_representation(self, instance):
        data = super().to_representation(instance)
        override = get_making_settings()['variant_overrides'].get(str(instance.pk))
        data['making_pct'] = str(override['rate']) if override else None
        data['making_mode'] = override.get('mode', 'percentage') if override else None
        return data

    def _sync_override(self, instance, raw_making, raw_mode='percentage'):
        def _upd(cfg):
            overrides = cfg['variant_overrides']
            if raw_making is None:
                overrides.pop(str(instance.pk), None)
            else:
                mode = raw_mode if raw_mode in ('percentage', 'per_gram') else 'percentage'
                overrides[str(instance.pk)] = {'mode': mode, 'rate': float(raw_making)}
        save_making_settings(_upd)

    def create(self, validated_data):
        raw_making = validated_data.pop('making_pct', None)
        raw_mode = validated_data.pop('making_mode', None) or 'percentage'
        if raw_making is None:
            central = get_making_settings()
            validated_data['making_pct'] = Decimal(str(central['rate'])) if central['mode'] == 'percentage' else Decimal('0')
        else:
            validated_data['making_pct'] = raw_making if raw_mode == 'percentage' else Decimal('0')
        instance = super().create(validated_data)
        self._sync_override(instance, raw_making, raw_mode)
        return instance

    def update(self, instance, validated_data):
        has_making = 'making_pct' in validated_data
        raw_making = validated_data.pop('making_pct', None)
        existing_override = get_making_settings()['variant_overrides'].get(str(instance.pk)) or {}
        raw_mode = validated_data.pop('making_mode', None) or existing_override.get('mode') or 'percentage'
        if has_making:
            if raw_making is None:
                central = get_making_settings()
                validated_data['making_pct'] = Decimal(str(central['rate'])) if central['mode'] == 'percentage' else Decimal('0')
            else:
                validated_data['making_pct'] = raw_making if raw_mode == 'percentage' else Decimal('0')
        instance = super().update(instance, validated_data)
        if has_making:
            self._sync_override(instance, raw_making, raw_mode)
        return instance

    def validate_making_pct(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError('Making charge cannot be negative.')
        return value

    def validate_barcode(self, value):
        value = value.strip()
        if value:
            matches = Variant.objects.filter(barcode__iexact=value)
            if self.instance:
                matches = matches.exclude(pk=self.instance.pk)
            if matches.exists():
                raise serializers.ValidationError('This barcode is already assigned to another variant.')
        return value


class VariantAdminViewSet(AdminModelViewSet):
    queryset = Variant.objects.all()
    serializer_class = VariantAdminSerializer


class StoneAdminSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)
    name = serializers.SerializerMethodField()

    class Meta:
        model = Stone
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at')

    def get_name(self, obj):
        return f'{obj.shape} {obj.carat}ct {obj.stone_type} · {obj.product.name}'


class StoneAdminViewSet(AdminModelViewSet):
    queryset = Stone.objects.select_related('product').all()
    serializer_class = StoneAdminSerializer


router.register('variants', VariantAdminViewSet, basename='variants')
router.register('stones', StoneAdminViewSet, basename='admin-stones')
register_model(router, 'banners', HomeBanner)
register_model(router, 'diamond-cuts', DiamondCut)
register_model(router, 'featured-products', FeaturedProduct)
register_model(router, 'gift-guides', GiftGuide)
register_model(router, 'videos', JewelleryVideo)
register_model(router, 'founder', FounderProfile)
register_model(router, 'insights', LatestInsight)
register_model(router, 'brand-differences', BrandDifference)
register_model(router, 'instagram-profile', InstagramProfile)


class InstagramPostAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = InstagramPost
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at')

    def validate(self, attrs):
        # A post needs an uploaded image or a post link the website can show directly.
        image = attrs.get('image', getattr(self.instance, 'image', None))
        video = attrs.get('video', getattr(self.instance, 'video', None))
        post_url = attrs.get('post_url', getattr(self.instance, 'post_url', ''))
        if video and not str(getattr(video, 'name', video)).lower().endswith(('.mp4', '.webm', '.mov')):
            raise serializers.ValidationError({'video': 'Upload an MP4, WebM or MOV video.'})
        if not image and not video and not post_url:
            raise serializers.ValidationError({'post_url': 'Upload an image or paste the Instagram post link.'})
        if not image and not video and not instagram_embed_url(post_url):
            raise serializers.ValidationError({'post_url': 'Paste a post or reel link, like https://www.instagram.com/p/ABC123/'})
        return attrs


class InstagramPostAdminViewSet(AdminModelViewSet):
    queryset = InstagramPost.objects.all()
    serializer_class = InstagramPostAdminSerializer


router.register('instagram-posts', InstagramPostAdminViewSet, basename='instagram-posts')
register_model(router, 'faqs', StoreFAQ)
register_model(router, 'navigation-feature', NavigationFeature)
register_model(router, 'home-sections', HomeSection)
register_model(router, 'home-promises', HomePromise)
register_model(router, 'home-occasions', HomeOccasion)
register_model(router, 'home-budgets', HomeBudget)


class CouponAdminSerializer(serializers.ModelSerializer):
    used_count = serializers.SerializerMethodField()

    class Meta:
        model = Coupon
        fields = ['id', 'code', 'discount_type', 'value', 'minimum_order', 'maximum_discount', 'is_active', 'used_count', 'created_at', 'updated_at']
        read_only_fields = ['id', 'used_count', 'created_at', 'updated_at']

    def get_used_count(self, obj):
        return Order.objects.filter(coupon_code__iexact=obj.code).exclude(status=Order.Status.CANCELLED).count()

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            data = data.copy()
        elif isinstance(data, dict):
            data = dict(data)
        if isinstance(data, dict):
            if data.get('maximum_discount') == '':
                data['maximum_discount'] = None
            if data.get('minimum_order') in ('', None):
                data['minimum_order'] = 0
        return super().to_internal_value(data)

    def validate_code(self, value):
        code = str(value or '').strip().upper()
        if not code:
            raise serializers.ValidationError('Enter a coupon code.')
        qs = Coupon.objects.filter(code__iexact=code)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('A coupon with this code already exists.')
        return code

    def validate(self, attrs):
        discount_type = attrs.get('discount_type', getattr(self.instance, 'discount_type', Coupon.DiscountType.PERCENTAGE))
        value = attrs.get('value', getattr(self.instance, 'value', None))
        minimum = attrs.get('minimum_order', getattr(self.instance, 'minimum_order', 0))
        maximum = attrs.get('maximum_discount', getattr(self.instance, 'maximum_discount', None))
        if value is not None and value <= 0:
            raise serializers.ValidationError({'value': 'Discount value must be greater than zero.'})
        if discount_type == Coupon.DiscountType.PERCENTAGE and value is not None and value > 100:
            raise serializers.ValidationError({'value': 'Percentage discount cannot exceed 100.'})
        if minimum is not None and minimum < 0:
            raise serializers.ValidationError({'minimum_order': 'Minimum order cannot be negative.'})
        if maximum is not None and maximum <= 0:
            raise serializers.ValidationError({'maximum_discount': 'Maximum discount must be greater than zero.'})
        return attrs


class CouponAdminViewSet(AdminModelViewSet):
    queryset = Coupon.objects.all()
    serializer_class = CouponAdminSerializer


router.register('coupons', CouponAdminViewSet, basename='admin-coupons')


class AdminDashboardView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'STOREFRONT'

    def get(self, request):
        from datetime import timedelta
        from django.db.models import Avg
        from core.models import ERPSettings

        today = timezone.localdate()
        start_30 = today - timedelta(days=29)

        all_orders = list(Order.objects.select_related('user').order_by('-created_at'))
        active_orders = [o for o in all_orders if o.status != Order.Status.CANCELLED]
        completed_orders = [o for o in all_orders if o.status in (Order.Status.CONFIRMED, Order.Status.SHIPPED, Order.Status.DELIVERED)]

        status_counts = {key: 0 for key, _ in Order.Status.choices}
        for o in all_orders:
            if o.status in status_counts:
                status_counts[o.status] += 1

        trend_map = {
            (start_30 + timedelta(days=i)).isoformat(): {'date': (start_30 + timedelta(days=i)).isoformat(), 'revenue': 0, 'orders': 0}
            for i in range(30)
        }
        today_iso = today.isoformat()
        today_orders = 0
        today_revenue = 0

        cat_sales = {}
        for o in active_orders:
            local_day = timezone.localtime(o.created_at).date().isoformat()
            amt = float(o.total or 0)
            if local_day == today_iso:
                today_orders += 1
                today_revenue += amt
            if local_day in trend_map:
                trend_map[local_day]['revenue'] += round(amt)
                trend_map[local_day]['orders'] += 1
            for item in (o.items or []):
                if not isinstance(item, dict):
                    continue
                slug = str(item.get('category') or 'uncategorized').strip().lower()
                qty = int(item.get('quantity') or 1)
                line_rev = float(item.get('unit_price') or 0) * qty
                bucket = cat_sales.setdefault(slug, {'units_sold': 0, 'revenue': 0.0})
                bucket['units_sold'] += qty
                bucket['revenue'] += line_rev

        categories_qs = list(Category.objects.all())
        active_prods_qs = list(Product.objects.filter(is_active=True).values('id', 'category_id'))
        prod_count_by_cat = {}
        for p in active_prods_qs:
            prod_count_by_cat[p['category_id']] = prod_count_by_cat.get(p['category_id'], 0) + 1

        top_categories = []
        for cat in categories_qs:
            sales_info = cat_sales.get(str(cat.slug or '').lower(), {'units_sold': 0, 'revenue': 0.0})
            top_categories.append({
                'category': cat.name,
                'slug': cat.slug,
                'products': prod_count_by_cat.get(cat.pk, 0),
                'units_sold': sales_info['units_sold'],
                'revenue': round(sales_info['revenue']),
            })
        top_categories.sort(key=lambda row: (row['revenue'], row['units_sold'], row['products']), reverse=True)

        revenue_total = sum(float(o.total or 0) for o in completed_orders)
        paid_count = len(completed_orders)

        stocks = list(InventoryStock.objects.all())
        variants_total = Variant.objects.count()
        in_stock_variants = Variant.objects.filter(in_stock=True).count()
        units_on_hand = sum(s.quantity for s in stocks)
        low_stock = sum(1 for s in stocks if 0 < s.quantity <= 3)
        out_of_stock = sum(1 for s in stocks if s.quantity == 0)

        inquiries_store = ERPSettings.objects.filter(key='storefront_inquiries').first()
        inquiries_list = list((inquiries_store.data or {}).get('items') or []) if inquiries_store else []
        inquiries_open = sum(1 for row in inquiries_list if str(row.get('status') or 'new').lower() == 'new')

        review_stats = Review.objects.aggregate(avg=Avg('rating'))
        making_cfg = get_making_settings()

        recent_orders = [{
            'id': str(o.pk),
            'number': o.number,
            'customer_name': (o.shipping_address or {}).get('full_name') or (o.user.name if o.user else '') or (o.user.email if o.user else 'Guest'),
            'customer_email': (o.user.email if o.user else '') or (o.shipping_address or {}).get('email', ''),
            'status': o.status,
            'source': o.source,
            'total': float(o.total or 0),
            'items_count': sum(int(i.get('quantity') or 1) for i in (o.items or []) if isinstance(i, dict)) or len(o.items or []),
            'created_at': o.created_at.isoformat(),
        } for o in all_orders[:6]]

        return Response({
            'products': Product.objects.count(),
            'active_products': len(active_prods_qs),
            'variants': variants_total,
            'in_stock_variants': in_stock_variants,
            'categories': len(categories_qs),
            'collections': Collection.objects.count(),
            'coupons_active': Coupon.objects.filter(is_active=True).count(),
            'orders': len(all_orders),
            'pending_orders': status_counts['pending_payment'] + status_counts['confirmed'],
            'revenue': round(revenue_total),
            'paid_orders_count': paid_count,
            'avg_order_value': round(revenue_total / paid_count) if paid_count else 0,
            'today_orders': today_orders,
            'today_revenue': round(today_revenue),
            'status_counts': status_counts,
            'inventory': {
                'variants': variants_total,
                'in_stock_variants': in_stock_variants,
                'units': units_on_hand,
                'low_stock': low_stock,
                'out_of_stock': out_of_stock,
            },
            'customers': User.objects.filter(is_staff=False).count(),
            'new_customers_30d': User.objects.filter(is_staff=False, created_at__date__gte=start_30).count(),
            'subscribers': NewsletterSubscriber.objects.filter(is_active=True).count(),
            'reviews_count': Review.objects.count(),
            'reviews_avg': round(float(review_stats['avg'] or 0), 1),
            'inquiries_open': inquiries_open,
            'inquiries_total': len(inquiries_list),
            'making': {
                'mode': making_cfg['mode'],
                'rate': making_cfg['rate'],
                'overrides': len(making_cfg['product_overrides']) + len(making_cfg['variant_overrides']),
            },
            'sales_trend': list(trend_map.values()),
            'top_categories': top_categories[:8],
            'recent_orders': recent_orders,
            'recent_inquiries': inquiries_list[:5],
        })


class AdminMakingSettingsView(APIView):
    """Manage centralized storefront making charges plus optional per-product / per-variant overrides."""
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'STOREFRONT'

    @staticmethod
    def _serialize():
        cfg = get_making_settings()
        prod_ids = [int(k) for k in cfg['product_overrides'].keys() if str(k).isdigit()]
        var_ids = [int(k) for k in cfg['variant_overrides'].keys() if str(k).isdigit()]
        prods = {str(p.pk): p for p in Product.objects.filter(pk__in=prod_ids)}
        vars_map = {str(v.pk): v for v in Variant.objects.select_related('product').filter(pk__in=var_ids)}

        product_overrides = []
        for pid, ov in cfg['product_overrides'].items():
            p = prods.get(str(pid))
            product_overrides.append({
                'product_id': str(pid),
                'product_name': p.name if p else f'Product #{pid}',
                'slug': p.slug if p else '',
                'mode': ov.get('mode', 'percentage'),
                'rate': ov.get('rate', 0),
            })
        variant_overrides = []
        for vid, ov in cfg['variant_overrides'].items():
            v = vars_map.get(str(vid))
            variant_overrides.append({
                'variant_id': str(vid),
                'sku': v.sku if v else f'Variant #{vid}',
                'product_name': v.product.name if v else '',
                'purity': v.purity if v else '',
                'metal': v.metal if v else '',
                'mode': ov.get('mode', 'percentage'),
                'rate': ov.get('rate', 0),
            })
        return {
            'mode': cfg['mode'],
            'rate': cfg['rate'],
            'product_overrides': product_overrides,
            'variant_overrides': variant_overrides,
        }

    def get(self, request):
        return Response(self._serialize())

    def patch(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        updates = {}

        if 'mode' in data:
            mode = str(data.get('mode') or '').lower()
            if mode not in ('percentage', 'per_gram'):
                return Response({'detail': 'Choose percentage or per_gram.'}, status=status.HTTP_400_BAD_REQUEST)
            updates['mode'] = mode

        if 'rate' in data:
            try:
                rate = float(data.get('rate'))
            except (TypeError, ValueError):
                return Response({'detail': 'Enter a valid making charge number.'}, status=status.HTTP_400_BAD_REQUEST)
            if rate < 0:
                return Response({'detail': 'Making charge cannot be negative.'}, status=status.HTTP_400_BAD_REQUEST)
            updates['rate'] = rate

        product_override = None
        if isinstance(data.get('product_override'), dict):
            ov = data['product_override']
            pid = str(ov.get('product_id') or '').strip()
            if not pid or not pid.isdigit() or not Product.objects.filter(pk=pid).exists():
                return Response({'detail': 'Choose a valid product for the override.'}, status=status.HTTP_400_BAD_REQUEST)
            ov_mode = str(ov.get('mode') or 'percentage').lower()
            if ov_mode not in ('percentage', 'per_gram'):
                return Response({'detail': 'Choose percentage or per_gram for the product override.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                ov_rate = float(ov.get('rate'))
            except (TypeError, ValueError):
                return Response({'detail': 'Enter a valid making charge number for the product override.'}, status=status.HTTP_400_BAD_REQUEST)
            if ov_rate < 0:
                return Response({'detail': 'Making charge cannot be negative.'}, status=status.HTTP_400_BAD_REQUEST)
            product_override = (pid, {'mode': ov_mode, 'rate': ov_rate})

        def _updater(cfg):
            if 'mode' in updates:
                cfg['mode'] = updates['mode']
            if 'rate' in updates:
                cfg['rate'] = updates['rate']
            if product_override:
                cfg['product_overrides'][product_override[0]] = product_override[1]
            if data.get('remove_product_id'):
                cfg['product_overrides'].pop(str(data['remove_product_id']), None)
            if data.get('remove_variant_id'):
                cfg['variant_overrides'].pop(str(data['remove_variant_id']), None)

        save_making_settings(_updater)
        return Response(self._serialize())


class AdminMetalRatesView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'RATES'

    def get(self, request):
        from pricing.serializer import MetalRateSerializer
        return Response(MetalRateSerializer(MetalRate.objects.all(), many=True).data)

    def post(self, request):
        from core.services.rates import STOREFRONT_GOLD_PURITIES, get_rates_record, sync_storefront_rates
        from pricing.serializer import MetalRateSerializer

        purity = str(request.data.get('purity') or '').strip().upper()
        instance = MetalRate.objects.filter(purity=purity).first()
        serializer = MetalRateSerializer(instance, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()

        # Keep ERP LiveMetalRate synced and mark manual mode when a storefront gold purity is saved explicitly.
        if purity in STOREFRONT_GOLD_PURITIES or purity == '9K':
            record = get_rates_record()
            rate_val = serializer.validated_data['rate_per_gram']
            if purity in STOREFRONT_GOLD_PURITIES:
                setattr(record, STOREFRONT_GOLD_PURITIES[purity], rate_val)
            else:
                record.extra_rates = {**(record.extra_rates or {}), 'gold9k': float(rate_val)}
            extra = dict(record.extra_rates or {})
            extra['rateMode'] = 'manual'
            record.extra_rates = extra
            record.source = 'manual'
            record.save()
            sync_storefront_rates(record)

        return Response(serializer.data, status=status.HTTP_200_OK if instance else status.HTTP_201_CREATED)


class AdminMetalRatesStatusView(APIView):
    """Combined storefront metal rates + Moonstar live API quote + Live/Manual override status."""
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'RATES'

    @staticmethod
    def _payload(live_error=''):
        from core.services.rates import get_rates_record, gold_purity_factors, rate_mode_of
        from core.services.settings import get_settings_data
        from pricing.serializer import MetalRateSerializer

        record = get_rates_record()
        provider = dict(record.provider_rates or {})
        return {
            'rates': MetalRateSerializer(MetalRate.objects.all(), many=True).data,
            'rate_mode': rate_mode_of(record),
            'live_gold_24k': provider.get('liveGold24k'),
            'live_silver': provider.get('liveSilver'),
            'live_updated_at': provider.get('liveUpdatedAt'),
            'source_row': record.source_row,
            'gold_factors': gold_purity_factors(get_settings_data()),
            'live_error': live_error,
        }

    def get(self, request):
        from core.services.rates import fetch_live_rates

        live_error = ''
        if str(request.query_params.get('refresh') or '').lower() in ('1', 'true', 'yes'):
            try:
                fetch_live_rates(force=True)
            except Exception as exc:
                live_error = str(exc)
        return Response(self._payload(live_error=live_error))

    def post(self, request):
        from core.services.rates import fetch_live_rates, get_rates_record, sync_storefront_rates, update_manual_rates
        from pricing.serializer import MetalRateSerializer

        mode = str(request.data.get('mode') or '').strip().lower()
        if mode == 'live':
            record = get_rates_record()
            extra = dict(record.extra_rates or {})
            extra['rateMode'] = 'live'
            record.extra_rates = extra
            record.source = 'moonstar-broadcast'
            record.save(update_fields=['extra_rates', 'source'])
            try:
                fetch_live_rates(force=True)
            except Exception as exc:
                # Fallback to cached Moonstar quote if already fetched earlier.
                if (record.provider_rates or {}).get('liveGold24k'):
                    update_manual_rates({'rateMode': 'live'})
                else:
                    return Response({'detail': f'Could not fetch Moonstar live rate: {exc}'}, status=status.HTTP_502_BAD_GATEWAY)
            return Response(self._payload())

        rates_map = request.data.get('rates')
        if not isinstance(rates_map, dict) or not rates_map:
            return Response({'detail': 'Provide rates to save.'}, status=status.HTTP_400_BAD_REQUEST)

        # Validate every submitted numeric rate
        cleaned = {}
        for purity, val in rates_map.items():
            key = str(purity or '').strip().upper()
            if val in ('', None):
                continue
            try:
                dec = Decimal(str(val))
            except Exception:
                return Response({'detail': f'Invalid rate for {key}.'}, status=status.HTTP_400_BAD_REQUEST)
            if dec < 0:
                return Response({'detail': f'Rate for {key} cannot be negative.'}, status=status.HTTP_400_BAD_REQUEST)
            cleaned[key] = dec

        erp_body = {}
        for purity, dec in cleaned.items():
            instance = MetalRate.objects.filter(purity=purity).first()
            ser = MetalRateSerializer(instance, data={'purity': purity, 'rate_per_gram': dec})
            ser.is_valid(raise_exception=True)
            ser.save()
            if purity.endswith('K') and purity[:-1].isdigit():
                erp_body[f'gold{purity[:-1]}k'] = float(dec)
        if erp_body:
            update_manual_rates(erp_body)
        else:
            sync_storefront_rates()
        return Response(self._payload())


def inventory_stock_data(stock):
    variant = stock.variant
    product = variant.product
    return {
        'id': str(stock.pk),
        'variant_id': str(variant.pk),
        'product_id': str(product.pk),
        'product_name': product.name,
        'product_image': (product.images or [''])[0] if isinstance(product.images, list) else '',
        'sku': variant.sku,
        'barcode': variant.barcode or '',
        'metal': variant.metal,
        'purity': variant.purity,
        'size': variant.size or '',
        'quantity': stock.quantity,
        'counted_quantity': stock.counted_quantity,
        'location': stock.location,
        'updated_at': stock.updated_at,
    }


class AdminInventoryView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'INVENTORY'

    def get(self, request):
        stocks = list(InventoryStock.objects.select_related('variant', 'variant__product').all())
        existing = {str(stock.variant_id) for stock in stocks}
        for variant in Variant.objects.select_related('product').all():
            if str(variant.pk) not in existing:
                stock, _ = InventoryStock.objects.get_or_create(variant=variant)
                stocks.append(stock)
        movements = InventoryMovement.objects.select_related('stock', 'stock__variant').all()[:20]
        return Response({
            'results': [inventory_stock_data(stock) for stock in stocks],
            'summary': {
                'variants': len(stocks),
                'units': sum(stock.quantity for stock in stocks),
                'low_stock': sum(1 for stock in stocks if 0 < stock.quantity <= 3),
                'out_of_stock': sum(1 for stock in stocks if stock.quantity == 0),
                'counted': sum(1 for stock in stocks if stock.counted_quantity is not None),
            },
            'movements': [{
                'id': str(movement.pk),
                'sku': movement.stock.variant.sku,
                'product_name': movement.stock.variant.product.name,
                'kind': movement.kind,
                'quantity_delta': movement.quantity_delta,
                'scan_code': movement.scan_code,
                'note': movement.note,
                'performed_by': movement.performed_by,
                'created_at': movement.created_at,
            } for movement in movements],
        })


class AdminInventoryScanView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'INVENTORY'

    def post(self, request):
        code = str(request.data.get('code', '')).strip()
        mode = str(request.data.get('mode', 'receive')).strip().lower()
        if not code:
            return Response({'code': ['Scan or enter a SKU/barcode.']}, status=status.HTTP_400_BAD_REQUEST)
        if mode not in {'receive', 'count'}:
            return Response({'mode': ['Choose receive or count mode.']}, status=status.HTTP_400_BAD_REQUEST)
        variant = Variant.objects.filter(Q(barcode__iexact=code) | Q(sku__iexact=code)).first()
        if not variant:
            return Response({'code': ['No product variant matches that barcode or SKU.']}, status=status.HTTP_404_NOT_FOUND)
        stock, _ = InventoryStock.objects.get_or_create(variant=variant)
        if mode == 'receive':
            stock.quantity += 1
            variant.in_stock = stock.quantity > 0
            variant.save(update_fields=['in_stock', 'updated_at'])
            kind = InventoryMovement.Kind.RECEIVED
            note = 'One unit received by scan.'
        else:
            stock.counted_quantity = (stock.counted_quantity or 0) + 1
            kind = InventoryMovement.Kind.COUNTED
            note = 'One unit added to physical count.'
        stock.save()
        InventoryMovement.objects.create(
            stock=stock,
            kind=kind,
            quantity_delta=1,
            scan_code=code,
            note=note,
            performed_by=request.user.name or request.user.email or 'Store admin',
        )
        return Response({'item': inventory_stock_data(stock), 'mode': mode}, status=status.HTTP_200_OK)


class AdminInventoryAdjustmentView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'INVENTORY'

    def post(self, request):
        variant_id = str(request.data.get('variant_id', '')).strip()
        try:
            delta = int(request.data.get('quantity_delta'))
        except (TypeError, ValueError):
            return Response({'quantity_delta': ['Enter a whole number adjustment.']}, status=status.HTTP_400_BAD_REQUEST)
        variant = Variant.objects.filter(pk=variant_id).first()
        if not variant:
            return Response({'variant_id': ['Choose a valid product variant.']}, status=status.HTTP_400_BAD_REQUEST)
        stock, _ = InventoryStock.objects.get_or_create(variant=variant)
        next_quantity = stock.quantity + delta
        if delta == 0 or next_quantity < 0:
            return Response({'quantity_delta': ['Adjustment must be non-zero and cannot make stock negative.']}, status=status.HTTP_400_BAD_REQUEST)
        stock.quantity = next_quantity
        stock.save()
        variant.in_stock = next_quantity > 0
        variant.save(update_fields=['in_stock', 'updated_at'])
        InventoryMovement.objects.create(
            stock=stock,
            kind=InventoryMovement.Kind.ADJUSTED,
            quantity_delta=delta,
            note=str(request.data.get('note', '')).strip()[:255],
            performed_by=request.user.name or request.user.email or 'Store admin',
        )
        return Response({'item': inventory_stock_data(stock)})


class AdminInventoryReconcileView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'INVENTORY'

    def post(self, request, stock_id):
        stock = InventoryStock.objects.filter(pk=stock_id).select_related('variant', 'variant__product').first()
        if not stock:
            return Response({'detail': 'Inventory item not found.'}, status=status.HTTP_404_NOT_FOUND)
        if stock.counted_quantity is None:
            return Response({'detail': 'Scan this item in physical count mode before reconciling.'}, status=status.HTTP_400_BAD_REQUEST)
        delta = stock.counted_quantity - stock.quantity
        stock.quantity = stock.counted_quantity
        stock.counted_quantity = None
        stock.save()
        stock.variant.in_stock = stock.quantity > 0
        stock.variant.save(update_fields=['in_stock', 'updated_at'])
        InventoryMovement.objects.create(
            stock=stock,
            kind=InventoryMovement.Kind.RECONCILED,
            quantity_delta=delta,
            note='On-hand stock reconciled to physical count.',
            performed_by=request.user.name or request.user.email or 'Store admin',
        )
        return Response({'item': inventory_stock_data(stock)})


class AdminInventoryResetCountsView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'INVENTORY'

    def post(self, request):
        updated = InventoryStock.objects.exclude(counted_quantity__isnull=True).update(counted_quantity=None)
        return Response({'reset': updated})


class AdminOrdersViewSet(viewsets.ReadOnlyModelViewSet):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'STOREFRONT'
    serializer_class = OrderSerializer
    queryset = Order.objects.all().select_related('user').order_by('-created_at')

    def get_serializer_class(self):
        class AdminOrderSerializer(OrderSerializer):
            customer_email = serializers.EmailField(source='user.email', read_only=True, allow_null=True)
            customer_name = serializers.CharField(source='user.name', read_only=True, allow_null=True)
            razorpay_order_id = serializers.CharField(read_only=True)
            razorpay_payment_id = serializers.CharField(read_only=True)

            class Meta(OrderSerializer.Meta):
                fields = OrderSerializer.Meta.fields + ['customer_email', 'customer_name', 'razorpay_payment_id']
                read_only_fields = fields
        return AdminOrderSerializer

    @action(detail=False, methods=['post'], url_path='draft', parser_classes=[JSONParser])
    def create_draft(self, request):
        """Create an unpaid staff-entered order using centrally priced variants."""
        customer_id = request.data.get('customer_id')
        customer = User.objects.filter(pk=customer_id).first() if customer_id else None
        if customer_id and not customer:
            return Response({'customer_id': ['Choose a registered customer.']}, status=status.HTTP_400_BAD_REQUEST)

        address = request.data.get('shipping_address')
        required_address = ('full_name', 'phone', 'line1', 'city', 'state', 'pincode')
        if not isinstance(address, dict) or any(not str(address.get(key, '')).strip() for key in required_address):
            return Response({'shipping_address': ['Enter the recipient, phone, street, city, state and PIN code.']}, status=status.HTTP_400_BAD_REQUEST)

        lines = request.data.get('items')
        if not isinstance(lines, list) or not lines:
            return Response({'items': ['Add at least one product.']}, status=status.HTTP_400_BAD_REQUEST)

        items = []
        subtotal = Decimal('0')
        for line in lines:
            variant_id = str(line.get('variant_id', '')).strip()
            try:
                quantity = int(line.get('quantity', 1))
            except (TypeError, ValueError):
                quantity = 0
            variant = Variant.objects.filter(pk=variant_id).first()
            if not variant or not variant.product.is_active:
                return Response({'items': [f'Product variant {variant_id or "(missing)"} is unavailable.']}, status=status.HTTP_400_BAD_REQUEST)
            if not variant.in_stock:
                return Response({'items': [f'{variant.sku} is currently out of stock.']}, status=status.HTTP_400_BAD_REQUEST)
            if quantity < 1 or quantity > 5:
                return Response({'items': ['Quantity must be between 1 and 5 per variant.']}, status=status.HTTP_400_BAD_REQUEST)

            price, _, _ = compute_variant_price(variant)
            subtotal += Decimal(str(price)) * quantity
            product = variant.product
            gallery_image = product.gallery.exclude(image='').first()
            image = gallery_image.image.url if gallery_image else (product.images[0] if isinstance(product.images, list) and product.images else None)
            if image and not image.startswith(('http://', 'https://')):
                image = request.build_absolute_uri(image)
            items.append({
                'variant_id': str(variant.pk), 'sku': variant.sku,
                'product_slug': product.slug, 'category': product.category.slug,
                'name': product.name, 'image': image, 'metal': variant.metal,
                'purity': variant.purity, 'size': variant.size,
                'unit_price': int(price), 'quantity': quantity,
            })

        now = timezone.now()
        shipping = get_shipping_fee()
        order = Order.objects.create(
            user=customer,
            number=next_order_number(),
            status=Order.Status.PENDING_PAYMENT,
            source=Order.Source.DRAFT_ORDER,
            items=items,
            subtotal=int(subtotal),
            discount=0,
            shipping=shipping,
            total=int(subtotal + shipping),
            shipping_address=address,
            payment_method='manual',
            status_history=[{
                'status': Order.Status.PENDING_PAYMENT,
                'label': 'Draft order created',
                'changed_at': now.isoformat(),
                'changed_by': request.user.name or request.user.email or 'Store admin',
            }],
        )
        return Response(self.get_serializer(order).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['patch'], parser_classes=[JSONParser])
    def status(self, request, pk=None):
        order = self.get_object()
        next_status = request.data.get('status')
        allowed = {choice for choice, _ in Order.Status.choices}
        if next_status not in allowed:
            return Response({'status': ['Choose a valid order status.']}, status=status.HTTP_400_BAD_REQUEST)
        previous_status = order.status
        transitions = {
            Order.Status.PENDING_PAYMENT: {Order.Status.CONFIRMED, Order.Status.CANCELLED},
            Order.Status.CONFIRMED: {Order.Status.SHIPPED, Order.Status.CANCELLED},
            Order.Status.SHIPPED: {Order.Status.DELIVERED},
            Order.Status.DELIVERED: set(),
            Order.Status.CANCELLED: set(),
        }
        if next_status != previous_status and next_status not in transitions[previous_status]:
            return Response({'status': [f'Cannot move an order from {previous_status.replace("_", " ")} to {next_status.replace("_", " ")} .']}, status=status.HTTP_400_BAD_REQUEST)
        order.status = next_status
        courier_name = str(request.data.get('courier_name') or '').strip()
        tracking_number = str(request.data.get('tracking_number') or '').strip()
        tracking_url = str(request.data.get('tracking_url') or '').strip()
        update_fields = ['status', 'status_history', 'updated_at']
        if courier_name or tracking_number or tracking_url:
            shipping_addr = dict(order.shipping_address or {})
            shipping_addr['tracking'] = {
                'courier_name': courier_name,
                'tracking_number': tracking_number,
                'tracking_url': tracking_url,
            }
            order.shipping_address = shipping_addr
            update_fields.append('shipping_address')
        if previous_status != next_status or courier_name or tracking_number or tracking_url:
            label = dict(Order.Status.choices)[next_status]
            if tracking_number:
                label = f'{label} ({courier_name + ": " if courier_name else ""}{tracking_number})'
            order.status_history = [*(order.status_history or []), {
                'status': next_status,
                'label': label,
                'changed_at': timezone.now().isoformat(),
                'changed_by': request.user.name or request.user.email or 'Store admin',
            }]
            order.save(update_fields=update_fields)
            if previous_status != next_status:
                send_order_email(order, event='status')
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=['post'], parser_classes=[JSONParser])
    def refund(self, request, pk=None):
        """Issue a Razorpay refund and cancel the paid online order."""
        import requests
        from django.conf import settings

        order = self.get_object()
        if not order.razorpay_payment_id:
            return Response({'detail': 'No Razorpay payment ID recorded for this order.'}, status=status.HTTP_400_BAD_REQUEST)
        if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
            return Response({'detail': 'Razorpay keys are not configured.'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        reason = str(request.data.get('reason') or 'Customer requested cancellation / refund').strip()[:140]
        try:
            resp = requests.post(
                f'https://api.razorpay.com/v1/payments/{order.razorpay_payment_id}/refund',
                auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                json={'notes': {'order_number': order.number, 'reason': reason}},
                timeout=12,
            )
            if resp.status_code >= 400:
                desc = ''
                try:
                    desc = str((resp.json().get('error') or {}).get('description') or '')
                except ValueError:
                    pass
                return Response({'detail': desc or 'Razorpay refund failed.'}, status=status.HTTP_400_BAD_REQUEST)
            refund_data = resp.json()
        except requests.RequestException:
            return Response({'detail': 'Could not reach Razorpay to process the refund.'}, status=status.HTTP_502_BAD_GATEWAY)

        shipping_addr = dict(order.shipping_address or {})
        shipping_addr['refund'] = {
            'refund_id': refund_data.get('id', ''),
            'amount': int((Decimal(str(refund_data.get('amount') or 0)) / 100)),
            'reason': reason,
            'created_at': timezone.now().isoformat(),
        }
        order.shipping_address = shipping_addr
        order.status = Order.Status.CANCELLED
        order.status_history = [*(order.status_history or []), {
            'status': Order.Status.CANCELLED,
            'label': f"Refunded via Razorpay ({refund_data.get('id', '')})",
            'changed_at': timezone.now().isoformat(),
            'changed_by': request.user.name or request.user.email or 'Store admin',
        }]
        order.save(update_fields=['status', 'shipping_address', 'status_history', 'updated_at'])
        send_order_email(order, event='status')
        return Response(self.get_serializer(order).data)


class AdminInquiriesView(APIView):
    """Manage customer inquiries, Gold Scheme requests and Back-in-stock alerts saved from /v1/contact/."""
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'STOREFRONT'

    def _load(self):
        from core.models import ERPSettings
        store, _ = ERPSettings.objects.get_or_create(key='storefront_inquiries', defaults={'data': {'items': []}})
        data = dict(store.data or {})
        return store, data, list(data.get('items') or [])

    def get(self, request, inquiry_id=None):
        _, _, items = self._load()
        return Response({'results': items})

    def patch(self, request, inquiry_id=None):
        store, data, items = self._load()
        next_status = str(request.data.get('status') or '').strip().lower()
        if next_status not in {'new', 'contacted', 'resolved'}:
            return Response({'status': ['Choose new, contacted or resolved.']}, status=status.HTTP_400_BAD_REQUEST)
        updated = None
        for row in items:
            if row.get('id') == inquiry_id:
                row['status'] = next_status
                updated = row
                break
        if not updated:
            return Response({'detail': 'Inquiry not found.'}, status=status.HTTP_404_NOT_FOUND)
        data['items'] = items
        store.data = data
        store.save(update_fields=['data', 'updated_at'])
        return Response(updated)

    def delete(self, request, inquiry_id=None):
        store, data, items = self._load()
        remaining = [row for row in items if row.get('id') != inquiry_id]
        if len(remaining) == len(items):
            return Response({'detail': 'Inquiry not found.'}, status=status.HTTP_404_NOT_FOUND)
        data['items'] = remaining
        store.data = data
        store.save(update_fields=['data', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)


router.register('orders', AdminOrdersViewSet, basename='admin-orders')

urlpatterns = [
    path('dashboard/', AdminDashboardView.as_view(), name='admin-dashboard'),
    path('inquiries/', AdminInquiriesView.as_view(), name='admin-inquiries'),
    path('inquiries/<str:inquiry_id>/', AdminInquiriesView.as_view(), name='admin-inquiry-detail'),
    path('metal-rates/', AdminMetalRatesView.as_view(), name='admin-metal-rates'),
    path('metal-rates/status/', AdminMetalRatesStatusView.as_view(), name='admin-metal-rates-status'),
    path('making-settings/', AdminMakingSettingsView.as_view(), name='admin-making-settings'),
    path('inventory/', AdminInventoryView.as_view(), name='admin-inventory'),
    path('inventory/scan/', AdminInventoryScanView.as_view(), name='admin-inventory-scan'),
    path('inventory/adjust/', AdminInventoryAdjustmentView.as_view(), name='admin-inventory-adjust'),
    path('inventory/reset-counts/', AdminInventoryResetCountsView.as_view(), name='admin-inventory-reset-counts'),
    path('inventory/<str:stock_id>/reconcile/', AdminInventoryReconcileView.as_view(), name='admin-inventory-reconcile'),
    path('', include(router.urls)),
]
