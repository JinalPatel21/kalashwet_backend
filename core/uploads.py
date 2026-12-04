"""Safe handling of user-uploaded files.

Uploads land in public media, so a file is only accepted when its content
matches an allowed kind. It is always stored under a random server-chosen
name with a normalized extension, so an upload can never be served as HTML,
SVG or script from our domain, and one upload can't overwrite or guess
another's path.
"""
from pathlib import Path
from uuid import uuid4

from django.core.files.storage import default_storage
from rest_framework.exceptions import ValidationError

IMAGE_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}
VIDEO_EXTENSIONS = {"mp4", "mov", "webm", "m4v"}
CAD_EXTENSIONS = {"3dm", "stl", "obj", "step", "stp", "zip"}

IMAGE = "image"
PDF = "pdf"
VIDEO = "video"
CAD = "cad"


def _extension(upload):
    return Path(upload.name or "").suffix.lower().lstrip(".")


def _image_extension(upload):
    from PIL import Image, UnidentifiedImageError

    try:
        upload.seek(0)
        with Image.open(upload) as img:
            fmt = img.format
            img.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return None
    finally:
        upload.seek(0)
    return IMAGE_FORMATS.get(fmt)


def _pdf_ok(upload):
    upload.seek(0)
    head = upload.read(5)
    upload.seek(0)
    return head == b"%PDF-"


def detect_extension(upload, kinds):
    """Return the extension to store `upload` under, or None if it is not one of `kinds`."""
    if IMAGE in kinds:
        ext = _image_extension(upload)
        if ext:
            return ext
    if PDF in kinds and _pdf_ok(upload):
        return "pdf"
    ext = _extension(upload)
    if VIDEO in kinds and ext in VIDEO_EXTENSIONS:
        return ext
    if CAD in kinds and ext in CAD_EXTENSIONS:
        return ext
    return None


def save_upload(upload, folder, kinds, field="file"):
    """Validate and store an upload; return its public URL. Raises ValidationError."""
    ext = detect_extension(upload, kinds)
    if ext is None:
        allowed = ", ".join(sorted(kinds))
        raise ValidationError({field: f"Unsupported file type. Allowed: {allowed}."})
    saved = default_storage.save(f"{folder.rstrip('/')}/{uuid4().hex}.{ext}", upload)
    return default_storage.url(saved)
