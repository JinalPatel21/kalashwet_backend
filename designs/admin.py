from django.contrib import admin
from designs.models import CustomDesignRequest, Design

admin.site.register(Design)
admin.site.register(CustomDesignRequest)
