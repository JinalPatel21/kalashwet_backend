from django.contrib import admin
from billing.models import Quotation, TaxInvoice

admin.site.register(TaxInvoice)
admin.site.register(Quotation)
