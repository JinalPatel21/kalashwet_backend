from django.urls import path
from core.views import (
    AccessCatalogView,
    AccessControlView,
    AccessMeView,
    AccessSyncRolesView,
    LiveRatesView,
    RatesView,
    SettingsOptionView,
    SettingsResetView,
    SettingsView,
    SystemAuditView,
    SystemActivityView,
    SystemBackupFileView,
    SystemBackupScheduleView,
    SystemBackupView,
    SystemFinancialYearCloseView,
    SystemGlobalSearchView,
    SystemResetView,
    SystemRestoreView,
)

access_urlpatterns = [
    path("", AccessControlView.as_view(), name="access-control"),
    path("me", AccessMeView.as_view(), name="access-me"),
    path("catalog", AccessCatalogView.as_view(), name="access-catalog"),
    path("roles", AccessControlView.as_view(), name="access-roles"),
    path("sync-modules", AccessSyncRolesView.as_view(), name="access-sync-modules"),
    path("control", AccessControlView.as_view(), name="access-control-alias"),
]

settings_urlpatterns = [
    path("", SettingsView.as_view(), name="erp-settings"),
    path("reset", SettingsResetView.as_view(), name="erp-settings-reset"),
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
    path("activity", SystemActivityView.as_view(), name="erp-system-activity"),
    path("search", SystemGlobalSearchView.as_view(), name="erp-system-search"),
    path("backup", SystemBackupView.as_view(), name="erp-system-backup"),
    path("backup-schedule", SystemBackupScheduleView.as_view(), name="erp-system-backup-schedule"),
    path("backup-files/<str:name>", SystemBackupFileView.as_view(), name="erp-system-backup-file"),
    path("fy-close", SystemFinancialYearCloseView.as_view(), name="erp-system-fy-close"),
    path("restore", SystemRestoreView.as_view(), name="erp-system-restore"),
    path("reset-transactions", SystemResetView.as_view(), name="erp-system-reset"),
    path("reset-all-data", SystemResetView.as_view(), name="erp-system-reset-all-data"),
]
