from django.db.models import Case, IntegerField, When
import re
from decimal import Decimal, InvalidOperation
from rest_framework import generics, pagination, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from pricing.services import WEB_DIAMOND_TYPES, compute_variant_price, product_diamond_type, WEB_HIDDEN_METALS
from . import image_opt as img
from .image_opt import opt_url
from .models import instagram_embed_url, BrandDifference, Category, Collection, DiamondCut, FeaturedProduct, FounderProfile, GiftGuide, HomeBanner, HomeBudget, HomeOccasion, HomePromise, HomeSection, InstagramPost, InstagramProfile, JewelleryVideo, LatestInsight, NavigationFeature, Product, Stone, StoreFAQ, Variant
from .serializer import (
    CategorySerializer, CollectionSerializer,
    ProductSummarySerializer, ProductDetailSerializer
)


class CatalogPagination(pagination.PageNumberPagination):
    page_size = 24
    page_size_query_param = 'page_size'
    max_page_size = 100


class HomeView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        banners = [
            {
                'id': str(banner.pk),
                'title': banner.title,
                'subtitle': banner.subtitle,
                'cta': banner.cta,
                'link': banner.link,
                'image': opt_url(request, banner.image, img.BANNER) if banner.image else None,
                'mobile_image': opt_url(request, banner.mobile_image, img.BANNER_PHONE) if banner.mobile_image else None,
            }
            for banner in HomeBanner.objects.filter(show_on_home=True, is_active=True)
            if banner.image
        ]
        diamond_cuts = [
            {
                'id': str(cut.pk),
                'name': cut.name,
                'image': opt_url(request, cut.image, img.ICON),
            }
            for cut in DiamondCut.objects.filter(show_on_home=True, is_active=True)
        ]
        collections = Collection.objects.all()[:8]
        bestsellers = Product.objects.filter(is_active=True, badge='Bestseller').select_related('category').prefetch_related('variants', 'stones', 'gallery')[:8]
        if not bestsellers.exists():
            bestsellers = Product.objects.filter(is_active=True).select_related('category').prefetch_related('variants', 'stones', 'gallery')[:8]
        new_arrivals = Product.objects.filter(is_active=True).order_by('-created_at').select_related('category').prefetch_related('variants', 'stones', 'gallery')[:8]
        featured_products = []
        for item in FeaturedProduct.objects.filter(is_active=True, product__is_active=True).select_related('product__category').prefetch_related('product__variants', 'product__stones', 'product__gallery')[:10]:  # 10 fills two rows of 5 on big screens
            product_data = ProductSummarySerializer(item.product, context={'request': request}).data
            product_data['images'] = [opt_url(request, item.image, img.TILE)]
            featured_products.append(product_data)
        gift_guides = [
            {'id': str(item.pk), 'title': item.title, 'image': opt_url(request, item.image, img.TILE), 'cta': item.cta, 'link': item.link}
            for item in GiftGuide.objects.filter(is_active=True)
        ]
        jewellery_videos = [
            {
                'id': str(item.pk),
                'title': item.title,
                'video': request.build_absolute_uri(item.video.url),
                'thumbnail': opt_url(request, item.thumbnail, img.TILE) if item.thumbnail else None,
            }
            for item in JewelleryVideo.objects.filter(is_active=True)
        ]
        founder = FounderProfile.objects.filter(is_active=True).first()
        founder_data = None
        if founder:
            founder_data = {
                'name': founder.name,
                'role': founder.role,
                'quote': founder.quote,
                'story': founder.story,
                'image': opt_url(request, founder.image, img.GALLERY),
            }
        latest_insights = [
            {
                'id': str(item.pk),
                'title': item.title,
                'excerpt': item.excerpt,
                'image': opt_url(request, item.image, img.TILE),
                'link': item.link,
            }
            for item in LatestInsight.objects.filter(is_active=True)[:8]
        ]
        brand_differences = [
            {
                'id': str(item.pk),
                'title': item.title,
                'subtitle': item.subtitle,
                'image': opt_url(request, item.image, img.TILE),
            }
            for item in BrandDifference.objects.filter(is_active=True)[:8]
        ]
        instagram_profile = InstagramProfile.objects.filter(is_active=True).first()
        instagram = {
            'handle': instagram_profile.handle,
            'profile_url': instagram_profile.profile_url,
        } if instagram_profile else None
        instagram_posts = [
            {
                'id': str(item.pk),
                'image': opt_url(request, item.image, img.TILE) if item.image else None,
                'embed_url': instagram_embed_url(item.post_url),
                'video': request.build_absolute_uri(item.video.url) if item.video else None,
                'alt_text': item.alt_text,
                'link': item.post_url or (instagram_profile.profile_url if instagram_profile else ''),
            }
            for item in InstagramPost.objects.filter(is_active=True)[:12]
            if item.image or item.video or instagram_embed_url(item.post_url)
        ]
        faqs = [
            {'id': str(item.pk), 'question': item.question, 'answer': item.answer}
            for item in StoreFAQ.objects.filter(is_active=True)[:20]
        ]
        # Home page layout from Central Admin: every section with its title, on/off and order.
        sections = [
            {'key': item.key, 'title': item.title, 'subtitle': item.subtitle, 'is_active': item.is_active}
            for item in HomeSection.objects.all()
        ]
        promises = [
            {'id': str(item.pk), 'title': item.title, 'text': item.text}
            for item in HomePromise.objects.filter(is_active=True)
        ]
        occasions = []
        for item in HomeOccasion.objects.filter(is_active=True).select_related('product').prefetch_related('product__gallery'):
            # An uploaded photo fills the tile; otherwise the chosen product's photo sits on the tile colour.
            image, is_photo = None, False
            if item.image:
                image, is_photo = opt_url(request, item.image, img.TILE), True
            elif item.product_id:
                images = ProductSummarySerializer(item.product, context={'request': request}).data.get('images') or []
                image = images[0] if images else None
            occasions.append({'id': str(item.pk), 'title': item.title, 'text': item.text, 'link': item.link, 'tint': item.tint or '#f3e6dc', 'image': image, 'is_photo': is_photo})
        budgets = [
            {'id': str(item.pk), 'label': item.label, 'amount': item.amount, 'link': item.link}
            for item in HomeBudget.objects.filter(is_active=True)
        ]
        navigation_feature = NavigationFeature.objects.filter(is_active=True).first()
        navigation_feature_data = {
            'eyebrow': navigation_feature.eyebrow,
            'title': navigation_feature.title,
            'cta': navigation_feature.cta,
            'link': navigation_feature.link,
            'image': opt_url(request, navigation_feature.image, img.TILE) if navigation_feature.image else None,
        } if navigation_feature else None

        return Response({
            'banners': banners,
            'diamond_cuts': diamond_cuts,
            'featured_collections': CollectionSerializer(collections, many=True, context={'request': request}).data,
            'featured_products': featured_products,
            'gift_guides': gift_guides,
            'jewellery_videos': jewellery_videos,
            'founder': founder_data,
            'latest_insights': latest_insights,
            'brand_differences': brand_differences,
            'instagram': instagram,
            'instagram_posts': instagram_posts,
            'faqs': faqs,
            'navigation_feature': navigation_feature_data,
            'sections': sections,
            'promises': promises,
            'occasions': occasions,
            'budgets': budgets,
            'bestsellers': ProductSummarySerializer(bestsellers, many=True, context={'request': request}).data,
            'new_arrivals': ProductSummarySerializer(new_arrivals, many=True, context={'request': request}).data,
        })


class CategoryListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    pagination_class = None


class CollectionListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    queryset = Collection.objects.all()
    serializer_class = CollectionSerializer
    pagination_class = None


def _display_price(product, params=None):
    """The price a listing shows (same variants as the shop card: filtered metal / purity, else gold)."""
    from .serializer import listing_variants

    cached = getattr(product, '_display_price', None)
    if cached is None:
        diamond = (params.get('diamond') or '').strip() if params else ''
        valid_diamond = diamond if diamond in dict(WEB_DIAMOND_TYPES) and product_diamond_type(product) else None
        cached = min((compute_variant_price(variant, valid_diamond)[0] for variant in listing_variants(product, params)), default=0)
        product._display_price = cached
    return cached


class ProductListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = ProductSummarySerializer
    pagination_class = CatalogPagination

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        if isinstance(response.data, dict):
            response.data['available'] = self._available_filters(request.query_params)
        return response

    @staticmethod
    def _available_filters(params):
        """Filter options that have at least one design in this category / collection / search,
        so the shop sidebar never offers a choice that shows nothing."""
        base = Product.objects.filter(is_active=True)
        if params.get('category'):
            base = base.filter(category__slug=params['category'])
        if params.get('collection'):
            base = base.filter(collection__slug=params['collection'])
        if str(params.get('in_stock') or '').lower() in ('true', '1', 'yes'):
            base = base.filter(variants__in_stock=True).exclude(variants__metal__in=WEB_HIDDEN_METALS).distinct()
        ids = base.values('id')
        gold = {'gold', 'rose_gold', 'white_gold'}
        # How many designs have each option (shown next to it in the sidebar).
        metal_products = {}
        web_variants = Variant.objects.filter(product_id__in=ids).exclude(metal__in=WEB_HIDDEN_METALS)  # no 925 silver on the website
        for product_id, metal in web_variants.values_list('product_id', 'metal').distinct():
            for key in (gold if metal in gold else {metal}):  # every gold piece is made in all three colours
                metal_products.setdefault(key, set()).add(product_id)
        purity_products = {}
        for product_id, purity in web_variants.values_list('product_id', 'purity').distinct():
            purity_products.setdefault(purity, set()).add(product_id)
        gender_products = {}
        for product_id, gender in base.values_list('id', 'gender'):
            for key in ({'women', 'men', 'unisex'} if gender == 'unisex' else {gender}):
                gender_products.setdefault(key, set()).add(product_id)
        shape_products = {}
        for product_id, shape in Stone.objects.filter(product_id__in=ids).values_list('product_id', 'shape'):
            for word in (shape or '').strip().lower().replace('-', ' ').split():
                shape_products.setdefault(word, set()).add(product_id)
        diamond_ids = set(base.filter(has_diamonds=True).values_list('id', flat=True))
        diamond_products = {key: set(diamond_ids) for key, _ in WEB_DIAMOND_TYPES} if diamond_ids else {}
        groups = {'metal': metal_products, 'purity': purity_products, 'gender': gender_products, 'shape': shape_products, 'diamond': diamond_products}
        result = {key: sorted(k for k in values if k) for key, values in groups.items()}
        result['counts'] = {key: {k: len(v) for k, v in values.items() if k} for key, values in groups.items()}
        return result

    def get_queryset(self):
        qs = Product.objects.filter(is_active=True).prefetch_related('variants', 'category', 'stones', 'gallery')
        params = self.request.query_params

        # Category filter
        category_slug = params.get('category')
        if category_slug:
            qs = qs.filter(category__slug=category_slug)

        # Collection filter
        collection_slug = params.get('collection')
        if collection_slug:
            qs = qs.filter(collection__slug=collection_slug)

        if str(params.get('in_stock') or '').lower() in ('true', '1', 'yes'):
            qs = qs.filter(variants__in_stock=True).exclude(variants__metal__in=WEB_HIDDEN_METALS).distinct()

        # Gender filter (comma separated, unisex matches all)
        gender = params.get('gender')
        if gender:
            genders = [g.strip() for g in gender.split(',') if g.strip()]
            if 'unisex' not in genders:
                genders.append('unisex')
            qs = qs.filter(gender__in=genders)

        # Metal filter (matches any variant)
        metal = params.get('metal')
        if metal:
            metals = [m.strip() for m in metal.split(',') if m.strip()]
            # Any gold variant can be made in yellow, rose or white gold (same price),
            # so asking for one gold colour matches every gold piece.
            gold_colours = {'gold', 'rose_gold', 'white_gold'}
            if gold_colours & set(metals):
                metals = sorted(set(metals) | gold_colours)
            qs = qs.filter(variants__metal__in=metals).distinct()

        # Purity filter (matches any variant)
        purity = params.get('purity')
        if purity:
            purities = [p.strip() for p in purity.split(',') if p.strip()]
            qs = qs.filter(variants__purity__in=purities).distinct()

        # Diamond type filter (natural, lab_grown, moissanite): matches diamond pieces
        # and prices cards in that diamond type.
        diamond = (params.get('diamond') or '').strip()
        if diamond and diamond in dict(WEB_DIAMOND_TYPES):
            from django.db.models import Q
            qs = qs.filter(Q(has_diamonds=True) | Q(stones__carat__gt=0)).distinct()

        # Search filter
        # Diamond shape (from the home page "diamond cuts" strip): products with a stone of that shape.
        shape = params.get('shape')
        if shape:
            from django.db.models import Q

            # Common spellings of the same cut; "Round" also finds "Round Brilliant".
            aliases = {'accsher': 'asscher', 'ascher': 'asscher', 'emerland': 'emerald', 'trilliant': 'trillion'}
            shape_q = Q()
            for value in [s.strip().lower() for s in shape.split(',') if s.strip()]:
                for name in {value, aliases.get(value, value)}:
                    shape_q |= Q(stones__shape__icontains=name)
            qs = qs.filter(shape_q).distinct()

        search = (params.get('search') or '').strip()
        if search:
            from django.db.models import Q

            # Every word must match somewhere ("oval pendant", "rose gold rings", "LR-0001"):
            # name, description, category, collection, diamond shape or a variant SKU.
            # A plural is also tried as singular ("rings" finds "Ring").
            for word in search.split()[:6]:
                stems = {word, word[:-1]} if len(word) > 3 and word.lower().endswith('s') else {word}
                word_q = Q()
                for stem in stems:
                    starts = r'\m' + re.escape(stem)  # from the start of a word: "ring" is not "earring"
                    word_q |= (
                        Q(name__iregex=starts) | Q(description__iregex=starts)
                        | Q(category__name__iregex=starts) | Q(collection__name__iregex=starts)
                        | Q(id__in=Stone.objects.filter(shape__icontains=stem).values('product_id'))
                        | Q(id__in=Variant.objects.filter(sku__icontains=stem).values('product_id'))
                    )
                qs = qs.filter(word_q)
            qs = qs.distinct()

        # Variant prices are computed dynamically from current metal rates,
        # so filter the matching products by their displayed cheapest price.
        min_raw = params.get('min_price')
        max_raw = params.get('max_price')
        if min_raw is not None or max_raw is not None:
            try:
                min_price = Decimal(min_raw) if min_raw is not None else None
                max_price = Decimal(max_raw) if max_raw is not None else None
                if (min_price is not None and min_price < 0) or (max_price is not None and max_price < 0):
                    raise InvalidOperation
            except InvalidOperation:
                raise ValidationError({'price': 'Enter a valid non-negative price.'})

            matching_ids = [
                product.pk for product in qs
                if (min_price is None or _display_price(product, params) >= min_price)
                and (max_price is None or _display_price(product, params) <= max_price)
            ]
            qs = qs.filter(pk__in=matching_ids)

        # Ordering. Prices aren't stored (they follow live metal rates), so a
        # price sort ranks products by the same displayed price in Python.
        ordering = params.get('ordering', '-created_at')
        if ordering in ('price', '-price'):
            ranked = sorted(qs, key=lambda product: _display_price(product, params), reverse=ordering == '-price')
            position = Case(*(When(pk=product.pk, then=index) for index, product in enumerate(ranked)),
                            output_field=IntegerField())
            return qs.order_by(position, 'pk') if ranked else qs.order_by('pk')
        if ordering == '-popularity':
            return qs.order_by('-review_count', '-rating', '-created_at')
        return qs.order_by('-created_at')


class ProductDetailView(generics.RetrieveAPIView):
    permission_classes = [AllowAny]
    queryset = Product.objects.filter(is_active=True).prefetch_related('variants', 'stones', 'category', 'collection', 'gallery')
    serializer_class = ProductDetailSerializer
    lookup_field = 'slug'


class ServiceabilityView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        pincode = request.query_params.get('pincode', '').strip()
        if not re.match(r'^[1-8]\d{5}$', pincode):
            return Response({
                'pincode': pincode,
                'deliverable': False,
                'estimated_days': None,
                'cod_available': False,
            })
        first_digit = int(pincode[0])
        return Response({
            'pincode': pincode,
            'deliverable': True,
            'estimated_days': 3 + (first_digit % 4),
            'cod_available': first_digit < 7,
        })


class ProductReviewsView(APIView):
    """GET  /v1/products/<slug>/reviews/  - visible reviews + star summary (+ your own review)
    POST /v1/products/<slug>/reviews/  - write or update your review (logged-in customers)
    DELETE /v1/products/<slug>/reviews/ - delete your review"""
    throttle_scope = 'review'

    def get_throttles(self):
        # Reading reviews is not limited; writing is.
        return super().get_throttles() if self.request.method != 'GET' else []

    def get_permissions(self):
        from rest_framework.permissions import IsAuthenticated
        return [AllowAny()] if self.request.method == 'GET' else [IsAuthenticated()]

    def _product(self, slug):
        from django.shortcuts import get_object_or_404
        return get_object_or_404(Product, slug=slug, is_active=True)

    @staticmethod
    def _author(user):
        first = (user.first_name or (user.name or '').split(' ')[0] or 'Customer').strip()
        last = (user.last_name or (' '.join((user.name or '').split(' ')[1:]))).strip()
        return f'{first} {last[0]}.' if last else first

    def _serialize(self, review, user=None):
        return {
            'id': review.id,
            'rating': review.rating,
            'title': review.title,
            'body': review.body,
            'author': self._author(review.user),
            'verified_buyer': review.is_verified_buyer,
            'created_at': review.created_at.isoformat(),
            'updated_at': review.updated_at.isoformat(),
            'is_mine': bool(user and user.is_authenticated and review.user_id == user.pk),
            'is_hidden': not review.is_active,
        }

    def get(self, request, slug):
        product = self._product(slug)
        visible = list(product.reviews.filter(is_active=True).select_related('user')[:100])
        counts = {str(star): 0 for star in range(1, 6)}
        for row in product.reviews.filter(is_active=True).values_list('rating', flat=True):
            counts[str(row)] = counts.get(str(row), 0) + 1
        mine = None
        if request.user and request.user.is_authenticated:
            own = product.reviews.filter(user=request.user).select_related('user').first()
            mine = self._serialize(own, request.user) if own else None
        return Response({
            'rating': float(product.rating or 0),
            'count': product.review_count,
            'stars': counts,
            'results': [self._serialize(r, request.user) for r in visible],
            'mine': mine,
            'can_review': bool(request.user and request.user.is_authenticated and not request.user.is_staff),
        })

    def post(self, request, slug):
        from catalog.models import Review
        from orders.models import Order

        if request.user.is_staff:
            return Response({'detail': 'Staff accounts cannot write customer reviews.'}, status=status.HTTP_403_FORBIDDEN)
        product = self._product(slug)
        try:
            rating = int(request.data.get('rating'))
        except (TypeError, ValueError):
            rating = 0
        if rating < 1 or rating > 5:
            return Response({'rating': ['Choose between 1 and 5 stars.']}, status=status.HTTP_400_BAD_REQUEST)
        title = str(request.data.get('title') or '').strip()[:120]
        body = str(request.data.get('body') or '').strip()
        if len(body) > 2000:
            return Response({'body': ['Please keep the review under 2000 characters.']}, status=status.HTTP_400_BAD_REQUEST)
        bought = any(
            str(item.get('product_slug')) == product.slug
            for order in Order.objects.filter(user=request.user, status__in=['confirmed', 'shipped', 'delivered']).only('items')
            for item in (order.items or [])
        )
        review = Review.objects.filter(product=product, user=request.user).first() or Review(product=product, user=request.user)
        review.rating, review.title, review.body, review.is_verified_buyer = rating, title, body, bought
        review.save()
        return Response(self._serialize(review, request.user), status=status.HTTP_201_CREATED)

    def delete(self, request, slug):
        product = self._product(slug)
        review = product.reviews.filter(user=request.user).first()
        if review:
            review.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class NewsletterSubscribeView(APIView):
    """POST /v1/newsletter/ {email} - footer "Email for new launches"."""
    permission_classes = [AllowAny]
    throttle_scope = 'newsletter'

    def post(self, request):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.core.validators import validate_email
        from catalog.models import NewsletterSubscriber

        email = str(request.data.get('email') or '').strip().lower()[:254]
        try:
            validate_email(email)
        except DjangoValidationError:
            return Response({'email': ['Enter a valid email address.']}, status=status.HTTP_400_BAD_REQUEST)
        subscriber, _ = NewsletterSubscriber.objects.get_or_create(email=email)
        if not subscriber.is_active:
            subscriber.is_active = True
            subscriber.save(update_fields=['is_active', 'updated_at'])
        # Same answer whether or not the email was already on the list.
        return Response({'detail': "Thank you! We'll email you about new launches."}, status=status.HTTP_201_CREATED)


class SitemapView(APIView):
    """GET /sitemap.xml — dynamic XML sitemap for storefront categories, collections and active products."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        from django.conf import settings
        from django.http import HttpResponse
        from xml.sax.saxutils import escape

        base_url = (getattr(settings, 'STOREFRONT_URL', '') or 'https://kalashwet.com').rstrip('/')
        urls = [
            f'{base_url}/',
            f'{base_url}/jewellery',
            f'{base_url}/gifts',
            f'{base_url}/track-order',
            f'{base_url}/size-guide',
            f'{base_url}/gold-scheme',
            f'{base_url}/about',
            f'{base_url}/contact',
            f'{base_url}/stores',
        ]
        for slug in Category.objects.values_list('slug', flat=True):
            urls.append(f'{base_url}/jewellery/{slug}')
        for slug in Collection.objects.values_list('slug', flat=True):
            urls.append(f'{base_url}/collections/{slug}')
        for slug in Product.objects.filter(is_active=True).values_list('slug', flat=True):
            urls.append(f'{base_url}/product/{slug}')

        body = ''.join(f'<url><loc>{escape(loc)}</loc></url>' for loc in urls)
        xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'
        return HttpResponse(xml, content_type='application/xml')
