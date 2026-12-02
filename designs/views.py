from django.db.models import Q
from rest_framework.response import Response

from core.base import ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView
from designs.models import CustomDesignRequest, Design
from designs.serializers import CustomDesignRequestSerializer, DesignSerializer


class DesignsView(ERPListCreateAPIView):
    """Search the design vault or create a design with validated uploads."""
    erp_module = "designs"
    erp_permission_key = "VAULT"
    serializer_class = DesignSerializer

    def get_queryset(self):
        queryset = Design.objects.active()
        category = self.request.query_params.get("category", "").strip()
        search = self.request.query_params.get("search", "").strip()
        if category and category.lower() != "all":
            queryset = queryset.filter(category__iexact=category)
        if search:
            queryset = queryset.filter(
                Q(design_number__icontains=search)
                | Q(title__icontains=search)
                | Q(description__icontains=search)
            )
        return queryset

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        return self.respond(self.get_serializer(instance).data, "Design added to vault.", 201)


class DesignDetailView(ERPRetrieveUpdateDestroyAPIView):
    """Retrieve, update, or soft-delete one design-vault record."""
    erp_module = "designs"
    erp_permission_key = "VAULT"
    serializer_class = DesignSerializer

    def get_queryset(self):
        return Design.objects.active()

    def get_object(self):
        lookup = str(self.kwargs[self.lookup_url_kwarg or self.lookup_field])
        queryset = self.get_queryset()
        if lookup.isdigit():
            obj = queryset.filter(pk=int(lookup)).first()
            if obj:
                return obj
        obj = queryset.filter(design_number__iexact=lookup).first()
        if obj:
            return obj
        from rest_framework.exceptions import NotFound
        raise NotFound("Design not found.")

    def retrieve(self, request, *args, **kwargs):
        return self.respond(self.get_serializer(self.get_object()).data)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return self.respond(self.get_serializer(updated).data, "Design updated.")

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=["is_active", "updated_at"])

    def destroy(self, request, *args, **kwargs):
        self.perform_destroy(self.get_object())
        return self.respond(message="Design removed.")


class CustomRequestsView(ERPListCreateAPIView):
    """List and create custom-design requests."""
    erp_module = "custom"
    erp_permission_key = "QUOTATION"
    serializer_class = CustomDesignRequestSerializer

    def get_queryset(self):
        return CustomDesignRequest.objects.active()

    def list(self, request, *args, **kwargs):
        rows = self.get_serializer(self.get_queryset(), many=True).data
        return Response({"success": True, "count": len(rows), "data": rows})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        return self.respond(self.get_serializer(instance).data, "Custom design request saved.", 201)
