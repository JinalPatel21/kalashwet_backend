"""Small, fast copies of uploaded pictures for the website.

Uploads stay exactly as they are. The website is sent a WebP copy resized to the width it is
shown at (a 2 MB banner PNG becomes roughly 150-250 KB), which is what page-speed tools look at.

Copies live next to the media files under ``opt/<width>/`` and are made the first time they are
needed (or ahead of time with ``python manage.py optimize_images``). If anything goes wrong
the original picture is used, so the website never shows a broken image because of this.
"""
import logging
import os
from io import BytesIO

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

logger = logging.getLogger(__name__)

# Width (in pixels) for each place a picture is shown. Large enough to stay sharp on phone screens.
BANNER = 1920
BANNER_PHONE = 1080
TILE = 800        # occasion tiles, collections, studio cards, Instagram, product cards
CATEGORY = 600
ICON = 320        # diamond-shape icons
GALLERY = 1600    # product page photos and zoom

QUALITY = 80
_SKIP = ('.svg', '.gif')


def _copy_name(name, width):
    root, _ = os.path.splitext(name)
    return f'opt/{width}/{root}.webp'


def _make_copy(field, name, copy_name, width):
    from PIL import Image, ImageOps

    with field.storage.open(name, 'rb') as source:
        image = Image.open(source)
        image = ImageOps.exif_transpose(image)
        if image.mode not in ('RGB', 'RGBA'):
            image = image.convert('RGBA' if 'transparency' in image.info or image.mode in ('LA', 'P') else 'RGB')
        if image.width > width:
            image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
        out = BytesIO()
        image.save(out, 'WEBP', quality=QUALITY, method=5)
    if default_storage.exists(copy_name):
        default_storage.delete(copy_name)
    default_storage.save(copy_name, ContentFile(out.getvalue()))


def optimized_name(field, width):
    """Storage name of the small copy (made if missing or older than the upload), or None."""
    if not field:
        return None
    name = field.name
    if not name or name.lower().endswith(_SKIP) or name.startswith('opt/'):
        return None
    copy_name = _copy_name(name, width)
    key = f'imgopt:{copy_name}'
    if cache.get(key):
        return copy_name
    try:
        fresh = default_storage.exists(copy_name)
        if fresh:
            try:
                fresh = default_storage.get_modified_time(copy_name) >= field.storage.get_modified_time(name)
            except (NotImplementedError, OSError):
                pass
        if not fresh:
            _make_copy(field, name, copy_name, width)
        cache.set(key, True, 60 * 60 * 24)
        return copy_name
    except Exception:  # missing file, unreadable picture, storage error: use the original
        logger.warning('Could not make a small copy of %s', name, exc_info=True)
        return None


def opt_url(request, field, width):
    """Full address of the small copy of ``field``, or of the original if no copy can be made."""
    if not field:
        return None
    copy_name = optimized_name(field, width)
    url = default_storage.url(copy_name) if copy_name else field.url
    return request.build_absolute_uri(url) if request else url
