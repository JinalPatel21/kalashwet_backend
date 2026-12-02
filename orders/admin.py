from django.contrib import admin
from orders.models import JobCard, ManufacturingOrder, Order

admin.site.register(Order)
admin.site.register(ManufacturingOrder)
admin.site.register(JobCard)
