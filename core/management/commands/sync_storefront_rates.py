from django.core.management.base import BaseCommand

from core.services.rates import sync_storefront_rates


class Command(BaseCommand):
    help = "Copy the ERP's current gold rates onto the storefront price table (pricing.MetalRate)."

    def handle(self, *args, **options):
        synced = sync_storefront_rates()
        if not synced:
            self.stdout.write(self.style.WARNING("No positive ERP gold rates to sync; storefront rates unchanged."))
            return
        for purity, rate in synced.items():
            self.stdout.write(f"{purity}: {rate:,.2f}/g")
        self.stdout.write(self.style.SUCCESS("Storefront gold rates synced from the ERP."))
