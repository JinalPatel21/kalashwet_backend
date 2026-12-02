from django.db import models
from django_filters.rest_framework import DjangoFilterBackend


class QuietDjangoFilterBackend(DjangoFilterBackend):
    """Skip rendering HTML filter dropdowns in DRF's browsable API."""

    def to_html(self, request, queryset, view):
        return ''


NON_FILTERABLE_FIELD_TYPES = (models.JSONField,)
TEXT_FIELD_TYPES = (models.CharField, models.TextField, models.EmailField)


def _concrete_fields(model, exclude):
    for field in model._meta.get_fields():
        if not getattr(field, 'concrete', False):
            continue
        if field.name in exclude:
            continue
        if isinstance(field, NON_FILTERABLE_FIELD_TYPES):
            continue
        yield field


def filterable_fields(model, exclude=()):
    """All concrete, non-JSON field names on `model` for DjangoFilterBackend."""
    exclude = {'id', *exclude}
    return [field.name for field in _concrete_fields(model, exclude)]


def searchable_fields(model, exclude=()):
    """Text field names on `model` for SearchFilter."""
    exclude = {'id', *exclude}
    return [field.name for field in _concrete_fields(model, exclude) if isinstance(field, TEXT_FIELD_TYPES)]
