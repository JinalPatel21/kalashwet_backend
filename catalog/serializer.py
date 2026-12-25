from rest_framework import serializers
from pricing.services import DIAMOND_TYPES, compute_variant_price, product_diamond_type
from .models import Category, Collection, Product, ProductMedia, Variant, Stone



GOLD_METALS = {'gold', 'rose_gold', 'white_gold'}


def listing_variants(product, params=None):
    """Variants a shop card is priced from.

    The shopper's metal / purity filter first; otherwise gold (a gold piece shows its
    gold price, not the cheaper 925 silver version). In-stock variants are preferred.
    """
    all_variants = list(product.variants.all())
    pool = [v for v in all_variants if v.in_stock] or all_variants
    params = params or {}
    metals = {m.strip() for m in (params.get('metal') or '').split(',') if m.strip()}
    purities = {p.strip() for p in (params.get('purity') or '').split(',') if p.strip()}
    if metals & GOLD_METALS:
        metals |= GOLD_METALS
    picked = [v for v in pool if (not metals or v.metal in metals) and (not purities or v.purity in purities)]
    if not metals and not purities:
        picked = [v for v in pool if v.metal in GOLD_METALS] or pool
    return picked or pool

class CategorySerializer(serializers.ModelSerializer):
    product_count = serializers.IntegerField(read_only=True)
    image = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = ['id', 'slug', 'name', 'image', 'product_count']

    def get_image(self, obj):
        if obj.image_file:
            url = obj.image_file.url
            request = self.context.get('request')
            return request.build_absolute_uri(url) if request else url
        return obj.image


class CollectionSerializer(serializers.ModelSerializer):
    image = serializers.SerializerMethodField()

    class Meta:
        model = Collection
        fields = ['id', 'slug', 'name', 'tagline', 'image']

    def get_image(self, obj):
        if obj.image_file:
            url = obj.image_file.url
            request = self.context.get('request')
            return request.build_absolute_uri(url) if request else url
        return obj.image


class StoneSerializer(serializers.ModelSerializer):
    type = serializers.CharField(source='stone_type')

    class Meta:
        model = Stone
        fields = ['type', 'count', 'carat', 'clarity', 'color', 'shape']


class ProductMediaSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductMedia
        fields = ['id', 'image', 'video', 'kind', 'metal', 'alt_text']


class VariantSerializer(serializers.ModelSerializer):
    price = serializers.SerializerMethodField()
    mrp = serializers.SerializerMethodField()
    price_breakup = serializers.SerializerMethodField()

    class Meta:
        model = Variant
        fields = [
            'id', 'sku', 'metal', 'purity', 'size',
            'gross_weight', 'net_weight', 'price', 'mrp',
            'price_breakup', 'in_stock', 'diamond_prices', 'stone_factor'
        ]

    def _get_price_data(self, obj):
        if not hasattr(obj, '_cached_pricing'):
            obj._cached_pricing = compute_variant_price(obj)
        return obj._cached_pricing

    def get_price(self, obj):
        return self._get_price_data(obj)[0]

    def get_mrp(self, obj):
        return self._get_price_data(obj)[1]

    def get_price_breakup(self, obj):
        return self._get_price_data(obj)[2]

    diamond_prices = serializers.SerializerMethodField()

    def get_diamond_prices(self, obj):
        """Price of this variant with each diamond type; {} when the piece has no diamonds."""
        if not product_diamond_type(obj.product):
            return {}
        result = {}
        for key, _ in DIAMOND_TYPES:
            price, mrp, breakup = compute_variant_price(obj, key)
            result[key] = {'price': price, 'mrp': mrp, 'price_breakup': breakup}
        return result


class ProductSummarySerializer(serializers.ModelSerializer):
    category = serializers.CharField(source='category.slug')
    images = serializers.SerializerMethodField()
    price = serializers.SerializerMethodField()
    mrp = serializers.SerializerMethodField()
    metal = serializers.SerializerMethodField()
    purity = serializers.SerializerMethodField()
    colour_images = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            'id', 'slug', 'name', 'category', 'images', 'colour_images',
            'price', 'mrp', 'metal', 'purity',
            'rating', 'review_count', 'badge', 'has_diamonds', 'gender'
        ]

    def _get_cheapest_variant(self, obj):
        if not hasattr(obj, '_cheapest_variant'):
            # Filter in Python so the view's prefetch_related('variants') is used
            # (.filter() would run one query per product).
            request = self.context.get('request')
            variants = listing_variants(obj, request.query_params if request else None)
            cheapest = None
            lowest_price = float('inf')
            for v in variants:
                price, mrp, _ = compute_variant_price(v)
                v._computed_price = price
                v._computed_mrp = mrp
                if price < lowest_price:
                    lowest_price = price
                    cheapest = v
            obj._cheapest_variant = cheapest
        return obj._cheapest_variant

    def get_colour_images(self, obj):
        """First photos for each metal colour, so a card can show the colour being filtered for."""
        request = self.context.get('request')
        result = {}
        for media in obj.gallery.all():
            if not media.metal or not media.image or media.video:
                continue
            urls = result.setdefault(media.metal, [])
            if len(urls) < 2:
                url = media.image.url
                urls.append(request.build_absolute_uri(url) if request else url)
        return result

    def get_images(self, obj):
        # Photos only (videos are shown on the product page); the cheapest variant's colour first.
        uploaded = [m for m in obj.gallery.all() if m.image and not m.video]
        colour = getattr(self._get_cheapest_variant(obj), 'metal', '')
        # Silver / platinum have no photos of their own: white gold looks the same.
        prefer = [colour] if colour in GOLD_METALS else [colour, 'white_gold']
        uploaded.sort(key=lambda m: prefer.index(m.metal) if m.metal in prefer else (len(prefer) if not m.metal else len(prefer) + 1))
        if uploaded:
            request = self.context.get('request')
            urls = [image.image.url for image in uploaded]
            return [request.build_absolute_uri(url) for url in urls] if request else urls
        return obj.images

    def get_price(self, obj):
        v = self._get_cheapest_variant(obj)
        return getattr(v, '_computed_price', 0) if v else 0

    def get_mrp(self, obj):
        v = self._get_cheapest_variant(obj)
        return getattr(v, '_computed_mrp', 0) if v else 0

    def get_metal(self, obj):
        v = self._get_cheapest_variant(obj)
        return v.metal if v else 'gold'

    def get_purity(self, obj):
        v = self._get_cheapest_variant(obj)
        return v.purity if v else '22K'


class ProductDetailSerializer(ProductSummarySerializer):
    collection = serializers.CharField(source='collection.slug', allow_null=True)
    variants = VariantSerializer(many=True, read_only=True)
    stones = StoneSerializer(many=True, read_only=True)
    gallery = ProductMediaSerializer(many=True, read_only=True)

    class Meta(ProductSummarySerializer.Meta):
        fields = ProductSummarySerializer.Meta.fields + [
            'description', 'collection', 'variants', 'stones',
            'certifications', 'sizes_available', 'height_mm', 'width_mm',
            'depth_mm', 'package_contents', 'gallery',
            'diamond_options', 'diamond_type'
        ]

    diamond_options = serializers.SerializerMethodField()
    diamond_type = serializers.SerializerMethodField()

    def get_diamond_options(self, obj):
        """Diamond types the customer can pick (none for plain gold)."""
        if not product_diamond_type(obj):
            return []
        return [{'key': key, 'label': label} for key, label in DIAMOND_TYPES]

    def get_diamond_type(self, obj):
        """The type the shown price is for (what the diamonds are recorded as)."""
        return product_diamond_type(obj)
