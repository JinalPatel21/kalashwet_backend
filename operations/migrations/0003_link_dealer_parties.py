from django.db import migrations


def link_existing_dealers(apps, schema_editor):
    """Make every existing diamond/bullion dealer party a purchase supplier."""
    from operations.supplier_sync import sync_supplier_for_party

    PartyAccount = apps.get_model("karigar", "PartyAccount")
    Supplier = apps.get_model("operations", "Supplier")
    for party in PartyAccount.objects.filter(is_active=True,
                                             party_type__in=["DIAMOND_SUPPLIER", "BULLION_SUPPLIER"]):
        sync_supplier_for_party(party, Supplier=Supplier)


class Migration(migrations.Migration):

    dependencies = [
        ('operations', '0002_exhibitionevent_insurancepolicy_tdsentry'),
        ('karigar', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(link_existing_dealers, migrations.RunPython.noop),
    ]
