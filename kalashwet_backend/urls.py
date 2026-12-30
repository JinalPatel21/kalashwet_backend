"""URL configuration for kalashwet_backend project."""
import os
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path

from accounting.urls import (
    expenses_urlpatterns,
    loans_urlpatterns,
    old_gold_urlpatterns,
    partners_urlpatterns,
    rozmel_urlpatterns,
)
from core.urls import (
    access_urlpatterns,
    rates_urlpatterns,
    settings_urlpatterns,
    system_urlpatterns,
)
from designs.urls import custom_urlpatterns
from karigar.urls import ledgers_urlpatterns, upad_urlpatterns
from orders.urls import erp_urlpatterns as order_erp_urlpatterns, jobcards_urlpatterns
from reports.urls import ca_urlpatterns, dashboard_urlpatterns, profit_loss_urlpatterns

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path('sitemap.xml', __import__('catalog.views', fromlist=['SitemapView']).SitemapView.as_view(), name='root-sitemap'),
    path('api-auth/', include('rest_framework.urls')),

    # Customer storefront and central admin APIs under /v1/
    path('v1/', include('user.urls')),
    path('v1/', include('catalog.urls')),
    path('v1/admin/', include('catalog.admin_api')),
    path('v1/', include('pricing.urls')),
    path('v1/', include('orders.urls')),
    path('v1/', include('payments.urls')),

    # All Jewellery ERP and operational APIs mounted directly under /v1/
    re_path(r'^v1/access/?', include((access_urlpatterns, 'erp-access'))),
    re_path(r'^v1/settings/?', include((settings_urlpatterns, 'erp-settings'))),
    re_path(r'^v1/rates/?', include((rates_urlpatterns, 'erp-rates'))),
    re_path(r'^v1/system/?', include((system_urlpatterns, 'erp-system'))),
    re_path(r'^v1/designs/?', include('designs.urls')),
    re_path(r'^v1/custom/?', include((custom_urlpatterns, 'erp-custom'))),
    re_path(r'^v1/manufacturing-orders/?', include((order_erp_urlpatterns, 'erp-orders'))),
    re_path(r'^v1/jobcards/?', include((jobcards_urlpatterns, 'erp-jobcards'))),
    re_path(r'^v1/karigars/?', include('karigar.urls')),
    re_path(r'^v1/ledgers/?', include((ledgers_urlpatterns, 'erp-ledgers'))),
    re_path(r'^v1/upad/?', include((upad_urlpatterns, 'erp-upad'))),
    re_path(r'^v1/billing/?', include('billing.urls')),
    re_path(r'^v1/inventory/?', include('inventory.urls')),
    re_path(r'^v1/operations/?', include('operations.urls')),
    re_path(r'^v1/rozmel/?', include((rozmel_urlpatterns, 'erp-rozmel'))),
    re_path(r'^v1/expenses/?', include((expenses_urlpatterns, 'erp-expenses'))),
    re_path(r'^v1/loans/?', include((loans_urlpatterns, 'erp-loans'))),
    re_path(r'^v1/old-gold/?', include((old_gold_urlpatterns, 'erp-old-gold'))),
    re_path(r'^v1/partners/?', include((partners_urlpatterns, 'erp-partners'))),
    re_path(r'^v1/dashboard/?', include((dashboard_urlpatterns, 'erp-dashboard'))),
    re_path(r'^v1/ca/?', include((ca_urlpatterns, 'erp-ca'))),
    re_path(r'^v1/profit-loss/?', include((profit_loss_urlpatterns, 'erp-profit-loss'))),
    re_path(r'^v1/crm/?', include(('crm.urls', 'erp-crm'))),
]

# The installed desktop app runs without DEBUG but has no web server in front
# of Django, so it turns on SERVE_MEDIA to have Django serve the photos itself.
_serve_media = settings.DEBUG or os.environ.get('SERVE_MEDIA', '').strip().lower() in ('1', 'true', 'yes')
if _serve_media:
    # Media with Range support so product videos start playing straight away.
    from catalog.media_views import serve_media

    urlpatterns += [
        re_path(r'^%s(?P<path>.*)$' % settings.MEDIA_URL.lstrip('/'), serve_media, {'document_root': settings.MEDIA_ROOT}),
    ]
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += [path('__debug__/', include('debug_toolbar.urls'))]
