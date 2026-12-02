from django.contrib import admin
from accounting.models import BusinessLoan, Expense, OldGoldVoucher, PartnerConfig, PartnerTransaction

admin.site.register(Expense)
admin.site.register(BusinessLoan)
admin.site.register(OldGoldVoucher)
admin.site.register(PartnerConfig)
admin.site.register(PartnerTransaction)
