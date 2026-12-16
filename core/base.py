"""Shared abstract base classes, field helpers, and DRF base views."""
from datetime import datetime, timezone
from time import time
from uuid import uuid4

from django.db import models
from rest_framework import generics
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_code(prefix):
    try:
        from core.services.sequences import next_document_code
        return next_document_code(prefix)
    except Exception as exc:  # noqa: BLE001 - numbering must never block a save
        import logging
        logging.getLogger(__name__).warning("Short number for %s not issued (%s); using a short fallback.", prefix, exc)
        short_tag = str(prefix or "DOC").strip().upper().replace("KS-", "")[:6] or "DOC"
        return f"{short_tag}-{uuid4().hex[:4].upper()}"


def MoneyField(**kwargs):
    kwargs.setdefault("max_digits", 14)
    kwargs.setdefault("decimal_places", 2)
    kwargs.setdefault("default", 0)
    return models.DecimalField(**kwargs)


def WeightField(**kwargs):
    kwargs.setdefault("max_digits", 10)
    kwargs.setdefault("decimal_places", 3)
    kwargs.setdefault("default", 0)
    return models.DecimalField(**kwargs)


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SoftDeleteQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_active=True)


class ActiveModel(TimeStampedModel):
    is_active = models.BooleanField(default=True, db_index=True)

    objects = SoftDeleteQuerySet.as_manager()

    class Meta:
        abstract = True


class ERPResponseMixin:
    erp_module = ""
    serializer_classes_by_method = {}

    def get_serializer_class(self):
        serializer_class = self.serializer_classes_by_method.get(self.request.method.upper())
        if serializer_class is not None:
            return serializer_class
        return super().get_serializer_class()

    @staticmethod
    def respond(data=None, message=None, status=200, **extra):
        body = {"success": True, **extra}
        if message is not None:
            body["message"] = message
        if data is not None:
            body["data"] = data
        return Response(body, status=status)

    @staticmethod
    def error(message, status=400, **extra):
        return Response({"success": False, "message": message, **extra}, status=status)


class ERPAPIView(ERPResponseMixin, APIView):
    """Base for non-CRUD endpoints and workflow actions."""
    from core.permissions import HasERPModuleAccess, IsERPStaff
    permission_classes = [IsAuthenticated, IsERPStaff, HasERPModuleAccess]


class ERPListCreateAPIView(ERPResponseMixin, generics.ListCreateAPIView):
    from core.permissions import HasERPModuleAccess, IsERPStaff
    permission_classes = [IsAuthenticated, IsERPStaff, HasERPModuleAccess]


class ERPListAPIView(ERPResponseMixin, generics.ListAPIView):
    from core.permissions import HasERPModuleAccess, IsERPStaff
    permission_classes = [IsAuthenticated, IsERPStaff, HasERPModuleAccess]


class ERPRetrieveUpdateDestroyAPIView(ERPResponseMixin, generics.RetrieveUpdateDestroyAPIView):
    from core.permissions import HasERPModuleAccess, IsERPStaff
    permission_classes = [IsAuthenticated, IsERPStaff, HasERPModuleAccess]
