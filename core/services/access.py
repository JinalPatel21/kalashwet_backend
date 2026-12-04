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
    ("CRM", "Showroom CRM & loyalty"),
    ("SCHEMES", "Gold saving schemes"),
    ("STAFF_HR", "Staff & commissions"),
    ("NOTIFICATIONS", "Client notifications"),
    ("SYSTEM_AUDIT", "System audit & backup"),
    ("SECURITY", "Security & access control"),
    ("STOREFRONT", "Online store admin"),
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
    def _normalize_perms(raw_perms):
        return {
            module: {
                "view": bool(permission.get("view") or permission.get("manage")),
                "manage": bool(permission.get("manage")),
            }
            for module, permission in (raw_perms or {}).items()
        }

    if not is_superuser:
        # Non-superuser roles can update permissions only for existing lower-ranked master roles,
        # and cannot create or delete master role definitions outside Admin Masters.
        role_map = {role.key: role for role in ERPRole.objects.all()}
        protected_keys = {role.key for role in role_map.values() if role.rank >= actor_rank}
        for role_data in roles:
            existing = role_map.get(role_data.get("key"))
            if existing and existing.rank < actor_rank:
                existing.permissions = _normalize_perms(role_data.get("permissions"))
                existing.save(update_fields=["permissions", "updated_at"])
    else:
        protected_keys = set()
        ERPRole.objects.all().delete()
        role_map = {}
        for role in roles:
            created = ERPRole.objects.create(
                key=role["key"],
                name=str(role["name"]).strip(),
                rank=int(role.get("rank", 10)),
                permissions=_normalize_perms(role.get("permissions")),
            )
            role_map[created.key] = created

    if not is_superuser:
        # Assignments to roles at or above the actor's rank (including the
        # actor's own) are kept as-is and cannot be overwritten from here.
        locked_emails = set(
            ERPRoleAssignment.objects.filter(role__key__in=protected_keys).values_list("email", flat=True)
        )
        ERPRoleAssignment.objects.exclude(role__key__in=protected_keys).delete()
    else:
        locked_emails = set()
        ERPRoleAssignment.objects.all().delete()

    for email, role_key in assignments.items():
        clean_email = str(email or "").lower().strip()
        if not clean_email or role_key not in role_map:
            continue
        if not is_superuser and (role_key in protected_keys or clean_email in locked_emails):
            # A non-superuser may only grant roles ranked below their own,
            # and may not re-assign anyone who holds such a role.
            continue
        ERPRoleAssignment.objects.update_or_create(
            email=clean_email,
            defaults={"role": role_map[role_key]},
        )

    return get_access_control_payload()


@transaction.atomic
def sync_roles_with_catalog():
    """Ensure every stored ERPRole has entries for all MODULES (defaulting Sub Admin/Admin view+manage=True for >=50)."""
    for role in ERPRole.objects.all():
        perms_map = dict(role.permissions or {})
        changed = False
        for key, _ in MODULES:
            if key not in perms_map:
                is_privileged = int(role.rank or 0) >= 50
                perms_map[key] = {"view": is_privileged, "manage": is_privileged}
                changed = True
        if changed:
            role.permissions = perms_map
            role.save(update_fields=["permissions", "updated_at"])
    return get_access_control_payload()
