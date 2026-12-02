from django.urls import path
from core.views import (
    AccessCatalogView,
    AccessControlView,
    AccessMeView,
    LiveRatesView,
    RatesView,
    SettingsOptionView,
    SettingsView,
    SystemAuditView,
    SystemBackupView,
    SystemResetView,
    SystemRestoreView,
)

access_urlpatterns = [
    path("", AccessControlView.as_view(), name="access-control"),
    path("me", AccessMeView.as_view(), name="access-me"),
    path("catalog", AccessCatalogView.as_view(), name="access-catalog"),
    path("roles", AccessControlView.as_view(), name="access-roles"),
    path("control", AccessControlView.as_view(), name="access-control-alias"),
]

settings_urlpatterns = [
    path("", SettingsView.as_view(), name="erp-settings"),
    path("options", SettingsOptionView.as_view(), name="erp-settings-option-add"),
    path("<str:category>/<str:option_type>", SettingsOptionView.as_view(), name="erp-settings-option"),
    path(
        "<str:category>/<str:option_type>/<str:identifier>",
        SettingsOptionView.as_view(),
        name="erp-settings-option-detail",
    ),
]

rates_urlpatterns = [
    path("", RatesView.as_view(), name="erp-rates"),
    path("live", LiveRatesView.as_view(), name="erp-rates-live"),
]

system_urlpatterns = [
    path("audit", SystemAuditView.as_view(), name="erp-system-audit"),
    path("backup", SystemBackupView.as_view(), name="erp-system-backup"),
    path("restore", SystemRestoreView.as_view(), name="erp-system-restore"),
    path("reset-transactions", SystemResetView.as_view(), name="erp-system-reset"),
]
