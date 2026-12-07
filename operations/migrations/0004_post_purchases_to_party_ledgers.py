"""Existing purchase bills: show them in the supplier's Artisans & Party
Ledgers khata (same entry new purchases get)."""
from django.db import migrations
from django.db.models import Q


def post_existing(apps, schema_editor):
    from operations.services import _purchase_summary

    PurchaseReceipt = apps.get_model("operations", "PurchaseReceipt")
    SupplierPayment = apps.get_model("operations", "SupplierPayment")
    PartyAccount = apps.get_model("karigar", "PartyAccount")
    PartyLedgerEntry = apps.get_model("karigar", "PartyLedgerEntry")

    def party_for(supplier):
        if supplier is None:
            return None
        pid = str((supplier.extra or {}).get("partyId") or "")
        if pid.isdigit():
            party = PartyAccount.objects.filter(pk=int(pid), is_active=True).first()
            if party:
                return party
        name = (supplier.name or "").strip()
        return PartyAccount.objects.filter(Q(name__iexact=name) | Q(firm_name__iexact=name), is_active=True).first() if name else None

    for receipt in PurchaseReceipt.objects.filter(is_active=True).select_related("supplier"):
        party = party_for(receipt.supplier)
        voucher = f"PUR-{receipt.receipt_number}-{receipt.pk}"
        if not party or PartyLedgerEntry.objects.filter(voucher_no=voucher).exists():
            continue
        carats, pieces, grams, summary = _purchase_summary(receipt.items)
        date = str(receipt.receipt_date or "")[:10]
        PartyLedgerEntry.objects.create(
            voucher_no=voucher, party=party, party_name=party.name, party_type=party.party_type,
            entry_date=date, category="PURCHASE_BILL", transaction_type="CREDIT", amount=receipt.total_amount,
            gold_weight_grams=grams, diamond_carats=carats, diamond_pieces=pieces, payment_mode="Purchase Bill",
            description=f"Purchase bill {receipt.receipt_number}: {summary}"[:300],
            extra={"purchaseId": str(receipt.pk), "receiptNumber": receipt.receipt_number},
        )
        if receipt.paid_amount and receipt.paid_amount > 0:
            PartyLedgerEntry.objects.create(
                voucher_no=f"{voucher}-PAID", party=party, party_name=party.name, party_type=party.party_type,
                entry_date=date, category="SUPPLIER_PAYMENT", transaction_type="DEBIT", amount=receipt.paid_amount,
                payment_mode=receipt.payment_mode or "Cash", description=f"Paid with purchase bill {receipt.receipt_number}",
                extra={"purchaseId": str(receipt.pk)},
            )

    # Supplier payments saved without a party (name did not match): link them.
    for payment in SupplierPayment.objects.filter(is_active=True).select_related("supplier"):
        party = party_for(payment.supplier)
        if party:
            PartyLedgerEntry.objects.filter(voucher_no=payment.voucher_no, party__isnull=True).update(
                party=party, party_name=party.name, party_type=party.party_type)


class Migration(migrations.Migration):
    dependencies = [
        ("operations", "0003_link_dealer_parties"),
        ("karigar", "0001_initial"),
    ]
    operations = [migrations.RunPython(post_existing, migrations.RunPython.noop)]
