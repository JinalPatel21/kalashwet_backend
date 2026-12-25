"""Run the website ↔ ERP order sync whenever either kind of order is saved."""
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import ManufacturingOrder, Order
from .web_sync import safe, sync_erp_status_to_web, sync_web_order


@receiver(post_save, sender=Order, dispatch_uid='web_order_to_erp')
def web_order_saved(sender, instance, raw=False, **kwargs):
    if raw:  # loading fixtures
        return
    order_id = instance.pk
    # After the save is final, so a failed checkout never leaves an ERP order behind.
    transaction.on_commit(lambda: _sync(order_id))


def _sync(order_id):
    order = Order.objects.select_related('user').filter(pk=order_id).first()
    if order:
        safe(sync_web_order, order)


@receiver(post_save, sender=ManufacturingOrder, dispatch_uid='erp_order_to_web')
def erp_order_saved(sender, instance, raw=False, **kwargs):
    if not raw:
        safe(sync_erp_status_to_web, instance)
