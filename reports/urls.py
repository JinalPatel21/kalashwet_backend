from django.urls import path
from reports.report_views import CAView, DashboardView, ProfitLossView

dashboard_urlpatterns = [
    path("", DashboardView.as_view(), name="dashboard-overview"),
]

ca_urlpatterns = [
    path("overview", CAView.as_view(action="overview"), name="ca-overview"),
    path("gstr1", CAView.as_view(action="gstr1"), name="ca-gstr1"),
    path("gstr3b", CAView.as_view(action="gstr3b"), name="ca-gstr3b"),
    path("stock-register", CAView.as_view(action="stock_register"), name="ca-stock-register"),
    path("profit-loss", CAView.as_view(action="profit_loss"), name="ca-profit-loss"),
    path("ageing", CAView.as_view(action="ageing"), name="ca-ageing"),
    path("stock-ageing", CAView.as_view(action="stock_ageing"), name="ca-stock-ageing"),
    path("balance-sheet", CAView.as_view(action="balance_sheet"), name="ca-balance-sheet"),
    path("cash-flow", CAView.as_view(action="cash_flow"), name="ca-cash-flow"),
]

profit_loss_urlpatterns = [
    path("", ProfitLossView.as_view(), name="profit-loss"),
]
