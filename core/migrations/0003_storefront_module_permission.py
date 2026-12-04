"""Grant the new STOREFRONT module to existing Admin/Sub Admin roles.

The storefront admin API used to accept any staff login. It now requires the
STOREFRONT ERP permission; roles ranked Admin (50) or above keep access, the
same default `sync_roles_with_catalog` applies to new modules. Lower roles
start without it and can be granted it in Access Control.
"""
from django.db import migrations


def grant(apps, schema_editor):
    ERPRole = apps.get_model("core", "ERPRole")
    for role in ERPRole.objects.all():
        perms = dict(role.permissions or {})
        if "STOREFRONT" in perms:
            continue
        privileged = int(role.rank or 0) >= 50
        perms["STOREFRONT"] = {"view": privileged, "manage": privileged}
        role.permissions = perms
        role.save(update_fields=["permissions"])


class Migration(migrations.Migration):
    dependencies = [("core", "0002_documentsequence")]
    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
