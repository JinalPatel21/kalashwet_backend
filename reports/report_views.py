from core.base import ERPAPIView
from reports.services.ca import (
    ageing_report,
    balance_sheet_report,
    ca_overview,
    ca_profit_loss_report,
    cash_flow_report,
    gstr1_report,
    gstr3b_report,
    stock_register_report,
)
from reports.services.dashboard import build_dashboard_summary
from reports.services.profit_loss import build_profit_loss
from reports.services.stock_ageing import stock_ageing_report


class DashboardView(ERPAPIView):
    erp_module = "OVERVIEW"
    erp_permission_key = "OVERVIEW"

    def get(self, request):
        return self.respond(build_dashboard_summary(request.query_params.get("date")))


class CAView(ERPAPIView):
    erp_module = "CA_REPORTS"
    erp_permission_key = "CA_REPORTS"
    action = "overview"

    def get(self, request):
        handlers = {
            "overview": ca_overview,
            "gstr1": gstr1_report,
            "gstr3b": gstr3b_report,
            "stock_register": stock_register_report,
            "profit_loss": ca_profit_loss_report,
            "ageing": ageing_report,
            "balance_sheet": balance_sheet_report,
            "cash_flow": cash_flow_report,
            "stock_ageing": stock_ageing_report,
        }
        handler = handlers.get(self.action, ca_overview)
        return self.respond(handler(request.query_params))


class ProfitLossView(ERPAPIView):
    erp_module = "PROFIT_LOSS"
    erp_permission_key = "PROFIT_LOSS"

    def get(self, request):
        return self.respond(build_profit_loss(request.query_params))
