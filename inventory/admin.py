from django.contrib import admin
from inventory.models import BullionStock, DiamondLot, InventoryCountSession, JewelleryStock, StockMovement

admin.site.register(JewelleryStock)
admin.site.register(BullionStock)
admin.site.register(DiamondLot)
admin.site.register(StockMovement)
admin.site.register(InventoryCountSession)
