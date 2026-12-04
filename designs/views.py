from uuid import uuid4
from django.db.models import Q
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.base import ERPAPIView, ERPListCreateAPIView, ERPRetrieveUpdateDestroyAPIView, now_iso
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


class CustomRequestCadReviewView(ERPAPIView):
    """Advance CAD version and record customer approval or revision feedback."""
    erp_module = "custom"
    erp_permission_key = "QUOTATION"

    def post(self, request, pk):
        obj = CustomDesignRequest.objects.active().filter(pk=int(pk)).first() if str(pk).isdigit() else None
        if not obj:
            return self.error("Custom design request not found.", status=404)
        extra = dict(obj.extra or {})
        action_status = str(request.data.get("cadApprovalStatus") or "SENT_FOR_APPROVAL").upper()
        version = int(request.data.get("cadVersion") or extra.get("cadVersion") or 1)
        if request.data.get("incrementVersion"):
            version += 1
        history = list(extra.get("cadHistory") or [])
        history.insert(0, {
            "version": version,
            "status": action_status,
            "feedback": request.data.get("cadFeedback") or "",
            "reviewedBy": request.data.get("reviewedBy") or obj.customer_name or "Client",
            "at": now_iso(),
        })
        token = str(extra.get("cadToken") or uuid4().hex[:12])
        extra.update({
            "cadToken": token,
            "cadApprovalStatus": action_status,
            "cadVersion": version,
            "cadFeedback": request.data.get("cadFeedback") or "",
            "cadApprovedAt": now_iso() if action_status == "APPROVED" else extra.get("cadApprovedAt", ""),
            "cadHistory": history[:25],
        })
        obj.extra = extra
        if action_status == "APPROVED":
            obj.status = "CAD_APPROVED"
        elif action_status == "REVISION_REQUESTED":
            obj.status = "CAD_REVISION"
        else:
            obj.status = "CAD_REVIEW"
        obj.save(update_fields=["extra", "status", "updated_at"])
        return self.respond(CustomDesignRequestSerializer(obj).data, f"CAD v{version} status updated to {action_status}.")


class PublicCadApprovalView(ERPAPIView):
    """Tokenized public client link to view & approve/revise a custom CAD design."""
    permission_classes = [AllowAny]
    throttle_scope = "public_lookup"

    @staticmethod
    def _find_by_token(token):
        return CustomDesignRequest.objects.active().filter(extra__cadToken=str(token)).first()

    def get(self, request, token):
        obj = self._find_by_token(token)
        if not obj:
            return self.error("CAD approval link not found or expired.", status=404)
        return self.respond(CustomDesignRequestSerializer(obj).data)

    def post(self, request, token):
        obj = self._find_by_token(token)
        if not obj:
            return self.error("CAD approval link not found or expired.", status=404)
        extra = dict(obj.extra or {})
        action_status = str(request.data.get("cadApprovalStatus") or "APPROVED").upper()
        if action_status not in {"APPROVED", "REVISION_REQUESTED"}:
            return self.error("Invalid client CAD action.", status=400)
        version = int(extra.get("cadVersion") or 1)
        history = list(extra.get("cadHistory") or [])
        history.insert(0, {
            "version": version,
            "status": action_status,
            "feedback": request.data.get("cadFeedback") or "",
            "reviewedBy": request.data.get("reviewedBy") or obj.customer_name or "Client",
            "at": now_iso(),
        })
        extra.update({
            "cadApprovalStatus": action_status,
            "cadFeedback": request.data.get("cadFeedback") or "",
            "cadApprovedAt": now_iso() if action_status == "APPROVED" else extra.get("cadApprovedAt", ""),
            "cadHistory": history[:25],
        })
        obj.extra = extra
        obj.status = "CAD_APPROVED" if action_status == "APPROVED" else "CAD_REVISION"
        obj.save(update_fields=["extra", "status", "updated_at"])
        return self.respond(CustomDesignRequestSerializer(obj).data, "Thank you! Your CAD response has been recorded.")
