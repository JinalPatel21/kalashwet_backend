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
from pricing.services import compute_variant_price, get_shipping_fee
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
    customer = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at', 'product', 'user', 'rating', 'title', 'body', 'is_verified_buyer')

    def get_customer(self, obj):
        return obj.user.email or obj.user.phone or str(obj.user_id)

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
    class Meta:
        model = Variant
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at')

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


router.register('variants', VariantAdminViewSet, basename='variants')
register_model(router, 'stones', Stone)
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
    class Meta:
        model = Coupon
        fields = ['id', 'code', 'discount_type', 'value', 'minimum_order', 'maximum_discount', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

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
        orders = Order.objects.all()
        return Response({
            'products': Product.objects.count(),
            'categories': Category.objects.count(),
            'orders': orders.count(),
            'pending_orders': orders.filter(status__in=['pending_payment', 'confirmed']).count(),
            'revenue': orders.filter(status__in=['confirmed', 'shipped', 'delivered']).aggregate(total=Sum('total'))['total'] or 0,
        })


class AdminMetalRatesView(APIView):
    # Staff need this ERP module permission, not just a staff login.
    permission_classes = [HasERPModuleAccess]
    erp_permission_key = 'RATES'

    def get(self, request):
        from pricing.serializer import MetalRateSerializer
        return Response(MetalRateSerializer(MetalRate.objects.all(), many=True).data)

    def post(self, request):
        from pricing.serializer import MetalRateSerializer
        purity = request.data.get('purity')
        instance = MetalRate.objects.filter(purity=purity).first()
        serializer = MetalRateSerializer(instance, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK if instance else status.HTTP_201_CREATED)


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

            class Meta(OrderSerializer.Meta):
                fields = OrderSerializer.Meta.fields + ['customer_email', 'customer_name']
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
        if previous_status != next_status:
            order.status_history = [*(order.status_history or []), {
                'status': next_status,
                'label': dict(Order.Status.choices)[next_status],
                'changed_at': timezone.now().isoformat(),
                'changed_by': request.user.name or request.user.email or 'Store admin',
            }]
            order.save(update_fields=['status', 'status_history', 'updated_at'])
            send_order_email(order, event='status')
        return Response(self.get_serializer(order).data)


router.register('orders', AdminOrdersViewSet, basename='admin-orders')

urlpatterns = [
    path('dashboard/', AdminDashboardView.as_view(), name='admin-dashboard'),
    path('metal-rates/', AdminMetalRatesView.as_view(), name='admin-metal-rates'),
    path('inventory/', AdminInventoryView.as_view(), name='admin-inventory'),
    path('inventory/scan/', AdminInventoryScanView.as_view(), name='admin-inventory-scan'),
    path('inventory/adjust/', AdminInventoryAdjustmentView.as_view(), name='admin-inventory-adjust'),
    path('inventory/reset-counts/', AdminInventoryResetCountsView.as_view(), name='admin-inventory-reset-counts'),
    path('inventory/<str:stock_id>/reconcile/', AdminInventoryReconcileView.as_view(), name='admin-inventory-reconcile'),
    path('', include(router.urls)),
]
