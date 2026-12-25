import os
import uuid
from django.db import models
from user.models import TimeStampedModel


def product_gallery_upload_to(instance, filename):
    extension = os.path.splitext(filename)[1].lower()[:10]
    return f'products/gallery/{uuid.uuid4().hex}{extension}'


class Category(TimeStampedModel):
    slug = models.SlugField(max_length=100, unique=True)
    name = models.CharField(max_length=100)
    image = models.CharField(max_length=500, blank=True, null=True)
    image_file = models.ImageField(upload_to='categories/', blank=True, null=True)

    class Meta:
        verbose_name_plural = 'Categories'
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def product_count(self):
        return self.products.filter(is_active=True).count()


class Collection(TimeStampedModel):
    slug = models.SlugField(max_length=100, unique=True)
    name = models.CharField(max_length=100)
    tagline = models.CharField(max_length=255, blank=True, default='')
    image = models.CharField(max_length=500, blank=True, null=True)
    image_file = models.ImageField(upload_to='collections/', blank=True, null=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class HomeBanner(TimeStampedModel):
    title = models.CharField(max_length=160)
    subtitle = models.CharField(max_length=300, blank=True, default='')
    cta = models.CharField(max_length=60, blank=True, default='Shop now')
    link = models.CharField(max_length=500, blank=True, default='/jewellery')
    image = models.ImageField(upload_to='banners/')
    # Optional tall picture for phones (e.g. 1080 x 1350). Without it phones show the wide picture.
    mobile_image = models.ImageField(upload_to='banners/mobile/', max_length=255, blank=True, null=True)
    show_on_home = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', '-created_at']
        verbose_name = 'Home banner'
        verbose_name_plural = 'Home banners'

    def __str__(self):
        return self.title


class DiamondCut(TimeStampedModel):
    name = models.CharField(max_length=80)
    image = models.ImageField(upload_to='diamond-cuts/')
    show_on_home = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class Product(TimeStampedModel):
    class Gender(models.TextChoices):
        WOMEN = 'women', 'Women'
        MEN = 'men', 'Men'
        KIDS = 'kids', 'Kids'
        UNISEX = 'unisex', 'Unisex'

    slug = models.SlugField(max_length=255, unique=True)
    name = models.CharField(max_length=255)
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name='products')
    collection = models.ForeignKey(Collection, on_delete=models.SET_NULL, null=True, blank=True, related_name='products')
    description = models.TextField(blank=True, default='')
    gender = models.CharField(max_length=20, choices=Gender.choices, default=Gender.WOMEN)
    rating = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    review_count = models.IntegerField(default=0)
    badge = models.CharField(max_length=50, blank=True, null=True)  # "Bestseller", "New", etc.
    has_diamonds = models.BooleanField(default=False)
    sizes_available = models.BooleanField(default=True)
    images = models.JSONField(default=list, blank=True)
    certifications = models.JSONField(default=list, blank=True)  # ["BIS Hallmark", "IGI"]
    height_mm = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    width_mm = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    depth_mm = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    package_contents = models.CharField(max_length=255, blank=True, default='')
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class ProductMedia(TimeStampedModel):
    class Kind(models.TextChoices):
        PRODUCT = 'product', 'Product image'
        LIFESTYLE = 'lifestyle', 'Lifestyle image'
        DIMENSIONS = 'dimensions', 'Dimensions image'
        PACKAGING = 'packaging', 'Packaging image'
        VIDEO = 'video', 'Video'

    METAL_CHOICES = [
        ('gold', 'Yellow Gold'),
        ('white_gold', 'White Gold'),
        ('rose_gold', 'Rose Gold'),
        ('platinum', 'Platinum'),
        ('silver', 'Silver'),
    ]

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='gallery')
    # A photo, or a video (with an optional photo as its cover).
    image = models.ImageField(upload_to=product_gallery_upload_to, max_length=255, blank=True)
    video = models.FileField(upload_to='products/videos/', max_length=255, blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.PRODUCT)
    # Shown only when the customer picks this metal colour; blank = every colour.
    metal = models.CharField(max_length=30, choices=METAL_CHOICES, blank=True, default='')
    alt_text = models.CharField(max_length=160, blank=True, default='')
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'created_at']
        verbose_name = 'Product gallery image'
        verbose_name_plural = 'Product gallery images'

    def __str__(self):
        return f'{self.product.name} - {self.get_kind_display()}'

    def clean(self):
        from django.core.exceptions import ValidationError

        if not self.image and not self.video:
            raise ValidationError('Upload a photo or a video.')
        if self.video and self.kind != self.Kind.VIDEO:
            self.kind = self.Kind.VIDEO


class FeaturedProduct(TimeStampedModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='home_featured_entries')
    image = models.ImageField(upload_to='featured-products/')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', '-created_at']

    def __str__(self):
        return f'Featured: {self.product.name}'


class GiftGuide(TimeStampedModel):
    title = models.CharField(max_length=80)
    image = models.ImageField(upload_to='gift-guides/')
    cta = models.CharField(max_length=60, default='Shop now')
    link = models.CharField(max_length=500, default='/jewellery')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'title']

    def __str__(self):
        return self.title


class JewelleryVideo(TimeStampedModel):
    title = models.CharField(max_length=120)
    video = models.FileField(upload_to='jewellery-videos/', max_length=255)
    thumbnail = models.ImageField(upload_to='jewellery-video-thumbnails/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'title']
        verbose_name = 'Jewellery video'
        verbose_name_plural = 'Jewellery videos'

    def __str__(self):
        return self.title


class FounderProfile(TimeStampedModel):
    name = models.CharField(max_length=120, default='Dixit Vithani')
    role = models.CharField(max_length=80, default='Founder')
    quote = models.CharField(max_length=255, blank=True, default='')
    story = models.TextField(blank=True, default='')
    image = models.ImageField(upload_to='founder/', max_length=255)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Founder profile'
        verbose_name_plural = 'Founder profile'

    def __str__(self):
        return self.name


class LatestInsight(TimeStampedModel):
    title = models.CharField(max_length=160)
    excerpt = models.CharField(max_length=300, blank=True, default='')
    image = models.ImageField(upload_to='insights/', max_length=255)
    link = models.CharField(max_length=500, blank=True, default='/jewellery')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', '-created_at']

    def __str__(self):
        return self.title


class BrandDifference(TimeStampedModel):
    title = models.CharField(max_length=140)
    subtitle = models.CharField(max_length=240, blank=True, default='')
    image = models.ImageField(upload_to='brand-differences/', max_length=255)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'title']

    def __str__(self):
        return self.title


class InstagramProfile(TimeStampedModel):
    handle = models.CharField(max_length=100, default='@kalashwet')
    profile_url = models.URLField(max_length=300, blank=True, default='')
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Instagram profile'
        verbose_name_plural = 'Instagram profile'

    def __str__(self):
        return self.handle


class InstagramPost(TimeStampedModel):
    # Image is optional: with only a post link, the website shows the post itself (Instagram embed).
    image = models.ImageField(upload_to='instagram/', max_length=255, blank=True, null=True)
    # Optional reel video file (MP4). Instagram's own player cannot autoplay; an uploaded video can.
    video = models.FileField(upload_to='instagram/videos/', max_length=255, blank=True, null=True)
    alt_text = models.CharField(max_length=160, blank=True, default='')
    post_url = models.URLField(max_length=300, blank=True, default='')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', '-created_at']

    def __str__(self):
        return self.alt_text or f'Instagram post {self.pk}'

    def clean(self):
        from django.core.exceptions import ValidationError

        if not self.image and not self.video and not self.post_url:
            raise ValidationError('Upload an image or paste the Instagram post link.')
        if not self.image and not self.video and not instagram_embed_url(self.post_url):
            raise ValidationError({'post_url': 'Paste a post or reel link, like https://www.instagram.com/p/ABC123/'})


def instagram_embed_url(post_url):
    """https://www.instagram.com/p/CODE/ (or /reel/, /tv/) -> its official embed address."""
    import re

    match = re.search(r'instagram\.com/(?:[\w.]+/)?(p|reel|reels|tv)/([\w-]+)', post_url or '')
    if not match:
        return ''
    kind = 'reel' if match.group(1) in ('reel', 'reels') else match.group(1)
    return f'https://www.instagram.com/{kind}/{match.group(2)}/embed/'


class StoreFAQ(TimeStampedModel):
    question = models.CharField(max_length=240)
    answer = models.TextField()
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'id']
        verbose_name = 'Store FAQ'
        verbose_name_plural = 'Store FAQs'

    def __str__(self):
        return self.question


class NavigationFeature(TimeStampedModel):
    eyebrow = models.CharField(max_length=80, default='The Kalashwet edit')
    title = models.CharField(max_length=120, default='Made to be treasured')
    cta = models.CharField(max_length=60, default='Discover more')
    link = models.CharField(max_length=500, default='/jewellery')
    image = models.ImageField(upload_to='navigation/', max_length=255)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Navigation feature'
        verbose_name_plural = 'Navigation feature'

    def __str__(self):
        return self.title


class HomeSection(TimeStampedModel):
    """One block of the website home page: its title, subtitle, on/off and position."""

    class Key(models.TextChoices):
        PROMISES = 'promises', 'Promise band'
        OCCASIONS = 'occasions', 'Shop by occasion'
        DIAMOND_CUTS = 'diamond_cuts', 'Shop by diamond shape'
        COLLECTIONS = 'collections', 'Collections'
        FEATURED = 'featured', 'Featured products'
        DIFFERENCE = 'difference', 'Brand difference cards'
        GIFTS = 'gifts', 'Gifts by budget'
        VIDEOS = 'videos', 'Jewellery videos'
        FOUNDER = 'founder', 'Founder story'
        INSIGHTS = 'insights', 'Insights'
        INSTAGRAM = 'instagram', 'Instagram gallery'
        FAQ = 'faq', 'FAQs'

    key = models.CharField(max_length=30, choices=Key.choices, unique=True)
    title = models.CharField(max_length=120, blank=True, default='')
    subtitle = models.CharField(max_length=240, blank=True, default='')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'key']
        verbose_name = 'Home section'
        verbose_name_plural = 'Home sections'

    def __str__(self):
        return self.title or self.get_key_display()


class HomePromise(TimeStampedModel):
    title = models.CharField(max_length=60)
    text = models.CharField(max_length=120, blank=True, default='')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'title']

    def __str__(self):
        return self.title


class HomeOccasion(TimeStampedModel):
    """A "Shop by occasion" tile. Shows the uploaded photo, else the chosen product's photo."""

    title = models.CharField(max_length=60)
    text = models.CharField(max_length=120, blank=True, default='')
    link = models.CharField(max_length=500, default='/jewellery')
    image = models.ImageField(upload_to='home-occasions/', max_length=255, blank=True, null=True)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, blank=True, null=True, related_name='home_occasions')
    tint = models.CharField(max_length=20, blank=True, default='#f3e6dc')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'title']

    def __str__(self):
        return self.title


class HomeBudget(TimeStampedModel):
    label = models.CharField(max_length=40, default='Under')
    amount = models.CharField(max_length=40)
    link = models.CharField(max_length=500, default='/jewellery')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'id']

    def __str__(self):
        return f'{self.label} {self.amount}'


class Variant(TimeStampedModel):
    class Metal(models.TextChoices):
        GOLD = 'gold', 'Gold'
        WHITE_GOLD = 'white_gold', 'White Gold'
        ROSE_GOLD = 'rose_gold', 'Rose Gold'
        PLATINUM = 'platinum', 'Platinum'
        SILVER = 'silver', 'Silver'

    class Purity(models.TextChoices):
        P24K = '24K', '24K'
        P22K = '22K', '22K'
        P18K = '18K', '18K'
        P14K = '14K', '14K'
        P10K = '10K', '10K'
        P9K = '9K', '9K'
        PT950 = 'PT950', 'PT950'
        S925 = 'S925', 'S925'

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='variants')
    sku = models.CharField(max_length=100, unique=True)
    barcode = models.CharField(max_length=120, blank=True, default='')
    metal = models.CharField(max_length=30, choices=Metal.choices, default=Metal.GOLD)
    purity = models.CharField(max_length=10, choices=Purity.choices, default=Purity.P22K)
    size = models.CharField(max_length=20, blank=True, null=True)
    gross_weight = models.DecimalField(max_digits=8, decimal_places=3)
    net_weight = models.DecimalField(max_digits=8, decimal_places=3)
    making_pct = models.DecimalField(max_digits=5, decimal_places=2, default=15.0)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=0.0)
    in_stock = models.BooleanField(default=True)
    # Share of the product's stones in this size: a 7.5" line bracelet drawn at
    # 7" has 7.5 / 7 of the diamonds. 1 = the stones as listed on the product.
    stone_factor = models.DecimalField(max_digits=6, decimal_places=4, default=1)

    class Meta:
        ordering = ['purity', 'size']

    def __str__(self):
        return f'{self.sku} ({self.purity} {self.metal})'


class InventoryStock(TimeStampedModel):
    """Store on-hand and counted quantities for each sellable product variant."""
    variant = models.OneToOneField(Variant, on_delete=models.CASCADE, related_name='inventory_stock')
    quantity = models.PositiveIntegerField(default=0)
    counted_quantity = models.PositiveIntegerField(null=True, blank=True)
    location = models.CharField(max_length=120, default='Main Store')

    class Meta:
        ordering = ['variant__sku']

    def __str__(self):
        return f'{self.variant.sku}: {self.quantity} in stock'


class InventoryMovement(models.Model):
    class Kind(models.TextChoices):
        RECEIVED = 'received', 'Received by scan'
        COUNTED = 'counted', 'Counted by scan'
        RECONCILED = 'reconciled', 'Stocktake reconciled'
        ADJUSTED = 'adjusted', 'Manual adjustment'

    stock = models.ForeignKey(InventoryStock, on_delete=models.CASCADE, related_name='movements')
    kind = models.CharField(max_length=20, choices=Kind.choices)
    quantity_delta = models.IntegerField(default=0)
    scan_code = models.CharField(max_length=120, blank=True, default='')
    note = models.CharField(max_length=255, blank=True, default='')
    performed_by = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.stock.variant.sku} {self.kind} ({self.quantity_delta:+d})'


class Stone(TimeStampedModel):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='stones')
    stone_type = models.CharField(max_length=50, default='Diamond')
    count = models.IntegerField(default=1)
    carat = models.DecimalField(max_digits=6, decimal_places=3, default=0.0)
    clarity = models.CharField(max_length=20, blank=True, default='SI')
    color = models.CharField(max_length=20, blank=True, default='G-H')
    shape = models.CharField(max_length=30, blank=True, default='Round')
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0.0)

    def __str__(self):
        return f'{self.stone_type} ({self.carat} ct) on {self.product.name}'


class Review(TimeStampedModel):
    """A customer's star rating and review of a product (one per customer per product)."""
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey('user.User', on_delete=models.CASCADE, related_name='product_reviews')
    rating = models.PositiveSmallIntegerField()  # 1-5 stars
    title = models.CharField(max_length=120, blank=True, default='')
    body = models.TextField(max_length=2000, blank=True, default='')
    # Bought this product (an order of it was confirmed, shipped or delivered).
    is_verified_buyer = models.BooleanField(default=False)
    # Staff can hide a review from the website without deleting it.
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['product', 'user'], name='one_review_per_customer_per_product')]

    def __str__(self):
        return f'{self.rating}* {self.product.name} by {self.user}'

    def save(self, *args, **kwargs):
        self.rating = max(1, min(5, int(self.rating or 1)))
        super().save(*args, **kwargs)
        refresh_product_rating(self.product)

    def delete(self, *args, **kwargs):
        product = self.product
        result = super().delete(*args, **kwargs)
        refresh_product_rating(product)
        return result


def refresh_product_rating(product):
    """Keep Product.rating / review_count equal to its visible reviews."""
    from django.db.models import Avg, Count

    stats = product.reviews.filter(is_active=True).aggregate(avg=Avg('rating'), count=Count('id'))
    product.rating = round(stats['avg'] or 0, 2)
    product.review_count = stats['count'] or 0
    product.save(update_fields=['rating', 'review_count'])


class NewsletterSubscriber(TimeStampedModel):
    """An email left in the website footer for new-launch news."""
    email = models.EmailField(unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.email
