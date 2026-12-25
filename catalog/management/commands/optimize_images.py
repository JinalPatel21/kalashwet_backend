"""Make the small website copies of every uploaded picture ahead of time.

    python manage.py optimize_images

Run it once after deploying, and again any time (it only makes copies that are missing or out of date).
Uploaded originals are never changed. New uploads also get their copy automatically the first
time the website asks for them, so running this is optional but makes the first visit faster.
"""
from django.core.management.base import BaseCommand

from catalog import image_opt as img
from catalog.models import (
    BrandDifference, Category, Collection, DiamondCut, FeaturedProduct, FounderProfile, GiftGuide,
    HomeBanner, HomeOccasion, InstagramPost, JewelleryVideo, LatestInsight, NavigationFeature, ProductMedia,
)

JOBS = [
    (HomeBanner, 'image', img.BANNER),
    (HomeBanner, 'mobile_image', img.BANNER_PHONE),
    (DiamondCut, 'image', img.ICON),
    (Category, 'image_file', img.CATEGORY),
    (Collection, 'image_file', img.TILE),
    (FeaturedProduct, 'image', img.TILE),
    (GiftGuide, 'image', img.TILE),
    (JewelleryVideo, 'thumbnail', img.TILE),
    (FounderProfile, 'image', img.GALLERY),
    (LatestInsight, 'image', img.TILE),
    (BrandDifference, 'image', img.TILE),
    (InstagramPost, 'image', img.TILE),
    (HomeOccasion, 'image', img.TILE),
    (NavigationFeature, 'image', img.TILE),
    (ProductMedia, 'image', img.TILE),      # product cards
    (ProductMedia, 'image', img.GALLERY),   # product page
]


class Command(BaseCommand):
    help = 'Make small WebP copies of uploaded pictures for faster pages (originals are not changed).'

    def handle(self, *args, **options):
        made = failed = 0
        for model, field_name, width in JOBS:
            for obj in model.objects.exclude(**{field_name: ''}).exclude(**{f'{field_name}__isnull': True}).iterator():
                field = getattr(obj, field_name)
                if img.optimized_name(field, width):
                    made += 1
                else:
                    failed += 1
            self.stdout.write(f'{model.__name__}.{field_name} @ {width}px done')
        self.stdout.write(self.style.SUCCESS(f'{made} copies ready, {failed} pictures used as they are.'))
