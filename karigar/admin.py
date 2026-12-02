from django.contrib import admin
from karigar.models import PartyAccount, PartyLedgerEntry, UpadEntry

admin.site.register(PartyAccount)
admin.site.register(PartyLedgerEntry)
admin.site.register(UpadEntry)
