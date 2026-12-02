from rest_framework.permissions import BasePermission

ACTION_FIELD = {
    'GET': 'view', 'HEAD': 'view', 'OPTIONS': 'view',
    'POST': 'add',
    'PUT': 'change', 'PATCH': 'change',
    'DELETE': 'delete',
}


class HasModulePermission(BasePermission):
    """Role-based module access driven by the RolePermission table
    (managed at runtime via /v1/role-permissions/). The module is the
    Django app the view lives in; a view can override it with a

    `permission_module` attribute. Superusers always pass; users without
    a role, or roles with no row for the module, are denied - fail closed."""

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_superuser:
            return True
        if user.role_id is None:
            return False
        if getattr(view, 'permission_submodule_for_object', None) is not None:
            return True
        from user.rbac import effective_permission, view_submodule

        module = getattr(view, 'permission_module', type(view).__module__.split('.')[0])
        flags = effective_permission(user.role_id, module, view_submodule(view))
        action = ACTION_FIELD.get(request.method, 'delete')
        return flags[action]

    def has_object_permission(self, request, view, obj):
        if getattr(view, 'permission_submodule_for_object', None) is None:
            return True
        user = request.user
        if user.is_superuser:
            return True
        if user.role_id is None:
            return False
        from user.rbac import effective_permission, object_submodule

        module = getattr(view, 'permission_module', type(view).__module__.split('.')[0])
        flags = effective_permission(user.role_id, module, object_submodule(view, obj))
        action = ACTION_FIELD.get(request.method, 'delete')
        return flags[action]