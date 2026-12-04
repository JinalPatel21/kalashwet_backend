from django.test import SimpleTestCase
from django.urls import resolve

from reports.services.dashboard import _cost_split, _effective_revenue, _in_range, _parse_range


class ReportsTests(SimpleTestCase):
    def test_date_range_and_effective_revenue_fallback(self):
        self.assertTrue(_in_range("2026-12-10", "2026-12-01", "2026-12-31"))
        self.assertFalse(_in_range("2026-11-30", "2026-12-01", "2026-12-31"))

        class DummyOrder:
            def __init__(self, total_amount, status, order_date):
                self.total_amount = total_amount
                self.status = status
                self.order_date = order_date

        rev = _effective_revenue(
            invoices=[],
            orders=[DummyOrder(50000, "BOOKED", "2026-12-01"), DummyOrder(10000, "CANCELLED", "2026-12-02")],
            start_date="2026-12-01",
            end_date="2026-12-31",
        )
        self.assertEqual(rev, 50000.0)

    def test_period_range_and_cost_split(self):
        from datetime import date

        today_str = date.today().isoformat()
        self.assertEqual(_parse_range({"period": "TODAY"}), (today_str, today_str))
        self.assertEqual(_parse_range({"period": "ALL"}), (None, None))
        split = _cost_split(64000, item_gold_hint=94000, item_dia_hint=198000, wages=13920, hallmarking=45)
        self.assertAlmostEqual(
            split["goldAndWages"] + split["diamonds"] + split["hallmarking"] + split["courier"],
            64000.0,
            places=2,
        )

    def test_report_urls_resolve_under_v1(self):
        for path in ("/v1/dashboard", "/v1/ca/gstr1", "/v1/profit-loss"):
            self.assertIsNotNone(resolve(path).func)
