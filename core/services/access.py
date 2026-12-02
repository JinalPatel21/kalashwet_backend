from django.db import transaction
from core.models import ERPRole, ERPRoleAssignment

MODULES = [
    ("OVERVIEW", "Dashboard"),
    ("ROZMEL", "Cashbook & daybook"),
    ("PARTNERS", "Partner accounts"),
    ("PROFIT_LOSS", "Profit & loss"),
    ("OLD_GOLD", "Old gold"),
    ("ORDERS", "Orders & workshop"),
    ("QUOTATION", "Quotations"),
    ("BILLING", "Invoices & billing"),
    ("KARIGAR", "Artisans & ledgers"),
    ("VAULT", "Design vault"),
    ("INVENTORY", "Inventory"),
    ("OPERATIONS", "Purchasing, returns & controls"),
    ("RATES", "Metal rates"),
    ("ERP_SETTINGS", "ERP settings"),
    ("EXPENSES", "Expenses"),
    ("CA_REPORTS", "Tax reports"),
    ("LOANS", "Loans"),
    ("SYSTEM_AUDIT", "System audit & backup"),
    ("SECURITY", "Security & access control"),
]

ROLE_LEVELS = [
    {"key": "sub-admin", "name": "Sub Admin", "rank": 80},
    {"key": "admin", "name": "Admin", "rank": 50},
    {"key": "user", "name": "User", "rank": 10},
]


def role_for(user):
    if user.is_superuser:
        return {"key": "superuser", "name": "Central superuser", "rank": 100}
    email = (user.email or "").strip().lower()
    assignment = ERPRoleAssignment.objects.select_related("role").filter(email=email).first()
    if not assignment:
        return None
    role = assignment.role
    return {"key": role.key, "name": role.name, "rank": role.rank, "permissions": role.permissions}


def perms(user):
    if user.is_superuser:
        return {key: {"view": True, "manage": True} for key, _ in MODULES}
    role = role_for(user)
    return (role or {}).get("permissions", {})


def get_access_control_payload():
    roles = [
        {"key": role.key, "name": role.name, "rank": role.rank, "permissions": role.permissions or {}}
        for role in ERPRole.objects.all()
    ]
    assignments = {
        row.email: row.role.key
        for row in ERPRoleAssignment.objects.select_related("role").all()
    }
    return {"roles": roles, "assignments": assignments}


@transaction.atomic
def save_access_control(roles, assignments, actor_rank, is_superuser):
    if not is_superuser:
        protected_roles = list(ERPRole.objects.filter(rank__gte=actor_rank))
        protected_keys = {role.key for role in protected_roles}
        ERPRole.objects.filter(rank__lt=actor_rank).delete()
    else:
        protected_keys = set()
        ERPRole.objects.all().delete()

    role_map = {}
    for role in ERPRole.objects.filter(key__in=protected_keys):
        role_map[role.key] = role

    for role in roles:
        normalized_perms = {
            module: {
                "view": bool(permission.get("view") or permission.get("manage")),
                "manage": bool(permission.get("manage")),
            }
            for module, permission in role["permissions"].items()
        }
        created = ERPRole.objects.create(
            key=role["key"],
            name=str(role["name"]).strip(),
            rank=int(role.get("rank", 10)),
            permissions=normalized_perms,
        )
        role_map[created.key] = created

    if not is_superuser:
        ERPRoleAssignment.objects.exclude(role__key__in=protected_keys).delete()
    else:
        ERPRoleAssignment.objects.all().delete()

    for email, role_key in assignments.items():
        clean_email = email.lower().strip()
        if clean_email and role_key in role_map:
            ERPRoleAssignment.objects.update_or_create(
                email=clean_email,
                defaults={"role": role_map[role_key]},
            )

    return get_access_control_payload()
