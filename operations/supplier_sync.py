"""Dealers added in Artisans & Party Ledgers become purchase suppliers.

A party of type DIAMOND_SUPPLIER or BULLION_SUPPLIER is mirrored into an
operations Supplier (linked by extra.partyId) so it appears in the
Purchasing desk supplier dropdown. Editing or deleting the party updates
or hides the supplier.
"""
from django.db.models.signals import post_save

SUPPLIER_TYPE_FOR_PARTY = {
    "DIAMOND_SUPPLIER": "DIAMOND",
    "BULLION_SUPPLIER": "GOLD_BULLION",
}


def sync_supplier_for_party(party, Supplier=None):
    if Supplier is None:
        from operations.models import Supplier
    supplier_type = SUPPLIER_TYPE_FOR_PARTY.get(str(party.party_type or "").upper())
    linked = Supplier.objects.filter(extra__partyId=str(party.pk)).first()
    if supplier_type is None:
        # No longer a dealer: hide the linked supplier, keep its history.
        if linked and linked.is_active:
            linked.is_active = False
            linked.save(update_fields=["is_active", "updated_at"])
        return linked
    values = {
        "name": (party.firm_name or "").strip() or party.name,
        "supplier_type": supplier_type,
        "phone": party.phone or "",
        "address": ", ".join(x for x in [party.address, party.city] if x),
        "gstin": party.gstin or "",
        "is_active": party.is_active,
    }
    if linked is None:
        same_name = (Supplier.objects.filter(is_active=True, name__iexact=values["name"])
                     .exclude(extra__has_key="partyId").first())
        if same_name is not None:
            same_name.extra = {**(same_name.extra or {}), "partyId": str(party.pk), "partyName": party.name}
            same_name.save(update_fields=["extra", "updated_at"])
            linked = same_name
    if linked is None:
        return Supplier.objects.create(**values, extra={"partyId": str(party.pk), "partyName": party.name})
    changed = [field for field, value in values.items() if getattr(linked, field) != value]
    for field in changed:
        setattr(linked, field, values[field])
    if changed:
        linked.save(update_fields=[*changed, "updated_at"])
    return linked


def _on_party_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        sync_supplier_for_party(instance)


def connect():
    from karigar.models import PartyAccount

    post_save.connect(_on_party_saved, sender=PartyAccount, dispatch_uid="party-supplier-sync")
