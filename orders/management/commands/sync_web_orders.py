"""Bring website orders into the ERP Orders board (safe to run more than once).

    python manage.py sync_web_orders           # show what would be added
    python manage.py sync_web_orders --apply   # add them
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from orders.models import ManufacturingOrder, Order
from orders.web_sync import sync_web_order


class Command(BaseCommand):
    help = 'Add confirmed website orders to the ERP Orders board (skips ones already there).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Save them (without it, only a preview is shown).')

    def handle(self, *args, **options):
        apply = options['apply']
        added = 0
        for order in Order.objects.select_related('user').order_by('created_at'):
            already = ManufacturingOrder.objects.active().filter(metadata__webOrderId=order.pk).exists()
            if already or order.status in ('pending_payment', 'cancelled'):
                continue
            if apply:
                with transaction.atomic():
                    made = sync_web_order(order)
                added += len(made)
                self.stdout.write(f'Added {", ".join(m.order_number for m in made)} ({order.status}, ₹{order.total})')
            else:
                added += 1
                self.stdout.write(f'Would add {order.number} ({order.status}, {order.payment_method}, ₹{order.total})')
        verb = 'Added' if apply else 'Would add'
        self.stdout.write(self.style.SUCCESS(f'{verb} {added} order(s).' + ('' if apply else ' Run again with --apply to save.')))
