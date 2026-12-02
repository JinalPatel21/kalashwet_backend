from django.contrib import admin
from core.models import ERPRole, ERPRoleAssignment, ERPSettings, LiveMetalRate, SystemBackupSnapshot

admin.site.register(ERPRole)
admin.site.register(ERPRoleAssignment)
admin.site.register(ERPSettings)
admin.site.register(LiveMetalRate)
admin.site.register(SystemBackupSnapshot)
