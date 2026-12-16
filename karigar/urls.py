from django.urls import path
from karigar.action_views import MaterialBalanceView, PartyActionView, PartyLedgerAliasView, PartyStatementView, UpadSettleView
from karigar.views import (
    KarigarDetailView, KarigarsCollectionView,
    LedgerDetailView, LedgersView,
    UpadDetailView, UpadView,
)

urlpatterns = [
    path("", KarigarsCollectionView.as_view(), name="karigar-list"),
    path("material-balance", MaterialBalanceView.as_view(), name="karigar-material-balance"),
    path("ledgers/<str:pk>", PartyLedgerAliasView.as_view(), name="karigar-ledger-alias"),
    path("voucher/<str:pk>", PartyLedgerAliasView.as_view(), name="karigar-voucher-alias"),
    path("<str:pk>/statement", PartyStatementView.as_view(), name="karigar-statement"),
    path("<str:pk>/issue-gold", PartyActionView.as_view(action="issue-gold"), name="karigar-issue-gold"),
    path("<str:pk>/issue-metal", PartyActionView.as_view(action="issue-metal"), name="karigar-issue-metal"),
    path("<str:pk>/receive-gold", PartyActionView.as_view(action="receive-gold"), name="karigar-receive-gold"),
    path("<str:pk>/return-metal", PartyActionView.as_view(action="return-metal"), name="karigar-return-metal"),
    path("<str:pk>/issue-diamonds", PartyActionView.as_view(action="issue-diamonds"), name="karigar-issue-diamonds"),
    path("<str:pk>/receive-diamonds", PartyActionView.as_view(action="receive-diamonds"), name="karigar-receive-diamonds"),
    path("<str:pk>/pay-cash", PartyActionView.as_view(action="pay-cash"), name="karigar-pay-cash"),
    path("<str:pk>/bhav-cut", PartyActionView.as_view(action="bhav-cut"), name="karigar-bhav-cut"),
    path("<str:pk>/receive-cash", PartyActionView.as_view(action="receive-cash"), name="karigar-receive-cash"),
    path("<str:pk>/charge-customer-gold", PartyActionView.as_view(action="charge-customer-gold"), name="customer-charge-gold"),
    path("<str:pk>/receive-customer-gold", PartyActionView.as_view(action="receive-customer-gold"), name="customer-receive-gold"),
    path("<str:pk>/labour-bill", PartyActionView.as_view(action="labour-bill"), name="karigar-labour-bill"),
    path("<str:pk>", KarigarDetailView.as_view(), name="karigar-detail"),
]

ledgers_urlpatterns = [
    path("", LedgersView.as_view(), name="ledger-list-create"),
    path("<str:pk>", LedgerDetailView.as_view(), name="ledger-detail"),
]

upad_urlpatterns = [
    path("", UpadView.as_view(), name="upad-list-create"),
    path("<str:pk>/settle", UpadSettleView.as_view(), name="upad-settle"),
    path("<str:pk>", UpadDetailView.as_view(), name="upad-detail"),
]
