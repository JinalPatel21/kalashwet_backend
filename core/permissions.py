from rest_framework.permissions import BasePermission


class IsERPStaff(BasePermission):
    message = "ERP staff access is required."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)


class HasERPModuleAccess(BasePermission):
    message = "You do not have access to this ERP module."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or not user.is_staff:
            return False
        if user.is_superuser:
            return True
        module = getattr(view, "erp_module", "")
        key = getattr(view, "erp_permission_key", module.upper())
        from core.models import ERPRoleAssignment
        email = (user.email or "").strip().lower()
        assignment = ERPRoleAssignment.objects.select_related("role").filter(email=email).first()
        if not assignment:
            return False
        permissions = assignment.role.permissions or {}
        # '*' grants every module, as the ERP client already treats it.
        permission = permissions.get(key) or permissions.get("*") or {}
        action = {
            "GET": "view", "HEAD": "view", "OPTIONS": "view",
            "POST": "manage", "PUT": "manage", "PATCH": "manage", "DELETE": "manage",
        }.get(request.method, "manage")
        return bool(permission.get(action) or permission.get("manage"))
