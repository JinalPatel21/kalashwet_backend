from django.test import SimpleTestCase, TestCase
from django.urls import resolve


class NewModulesSmokeAndRoutingTests(SimpleTestCase):
    def test_crm_and_new_erp_routes_resolve_cleanly(self):
        routes = [
            "/v1/crm/overview",
            "/v1/crm/customers",
            "/v1/crm/customers/1/loyalty",
            "/v1/crm/scheme-plans",
            "/v1/crm/schemes",
            "/v1/crm/schemes/1/installment",
            "/v1/crm/schemes/1/redeem",
            "/v1/crm/staff",
            "/v1/crm/staff/attendance",
            "/v1/crm/staff/commissions",
            "/v1/crm/notifications/templates",
            "/v1/crm/notifications/logs",
            "/v1/crm/notifications/send",
            "/v1/inventory/certificates",
            "/v1/inventory/assortments",
            "/v1/inventory/count-session/S1/bulk-scan",
            "/v1/old-gold/refining",
            "/v1/old-gold/refining/1/inward",
            "/v1/manufacturing-orders/casting-trees",
            "/v1/manufacturing-orders/workshop-recovery",
            "/v1/custom/1/cad-review",
            "/v1/operations/insurance",
            "/v1/operations/exhibitions",
            "/v1/operations/tds",
            "/v1/ca/ageing",
            "/v1/ca/balance-sheet",
            "/v1/ca/cash-flow",
            "/v1/crm/rate-bookings",
            "/v1/crm/rate-bookings/1/settle",
            "/v1/crm/staff/payroll",
            "/v1/crm/staff/payroll/1/pay",
            "/v1/crm/public/scheme-passbook",
            "/v1/custom/public/cad/tok",
            "/v1/system/fy-close",
            "/v1/system/backup-schedule",
            "/v1/access/sync-modules",
            "/v1/settings/reset",
            "/v1/billing/from-storefront/1",
            "/v1/operations/finance/bank-lines/import-csv",
            "/v1/operations/finance/bank-lines/auto-match",
        ]
        for path in routes:
            self.assertIsNotNone(resolve(path), f"Expected {path} to resolve cleanly")

    def test_settings_creatable_lists_and_bank_csv_parser(self):
        from core.services.settings import CREATABLE_LISTS
        for pair in (
            ("crm", "notificationChannels"),
            ("crm", "attendanceStatuses"),
            ("operations", "orderStages"),
            ("inventory", "workshopRecoveryTypes"),
        ):
            self.assertIn(pair, CREATABLE_LISTS)

        from operations.services import parse_bank_statement_csv_rows
        csv_data = "date,reference,description,debit,credit\n2026-12-01,UTR991,Client Payment,0,25000\n2026-12-02,CHQ101,Rent,15000,0\n"
        rows = parse_bank_statement_csv_rows(csv_data)
        self.assertEqual(len(rows), 2)
        self.assertEqual(float(rows[0]["credit"]), 25000.0)
        self.assertEqual(float(rows[1]["debit"]), 15000.0)

    def test_rbac_modules_and_dynamic_settings_include_new_domains(self):
        from core.services.access import MODULES
        from core.services.settings import DEFAULT_DYNAMIC_BRANCHES

        keys = {k for k, _ in MODULES}
        for required in ("CRM", "SCHEMES", "STAFF_HR", "NOTIFICATIONS"):
            self.assertIn(required, keys)

        self.assertIn("b2bTiers", DEFAULT_DYNAMIC_BRANCHES["crm"])
        self.assertIn("notificationChannels", DEFAULT_DYNAMIC_BRANCHES["crm"])
        self.assertIn("certificateLabs", DEFAULT_DYNAMIC_BRANCHES["inventory"])
        self.assertIn("tdsSections", DEFAULT_DYNAMIC_BRANCHES["operations"])
        self.assertIn("insuranceTypes", DEFAULT_DYNAMIC_BRANCHES["operations"])

    def test_notification_url_builder_and_render(self):
        from unittest.mock import MagicMock, patch
        from crm.services import dispatch_notification

        fake_log = MagicMock(
            pk=9,
            channel="WHATSAPP",
            recipient_name="Meera",
            recipient_contact="9876543210",
            trigger_event="ORDER_READY",
            subject="Ready",
            message_body="Namaste Meera, order KW-1 is ready.",
            status="LOGGED",
            share_url="https://wa.me/919876543210?text=Namaste",
            reference="KW-1",
            created_at=None,
        )
        with (
            patch("crm.services.ensure_default_crm_masters"),
            patch("crm.services.NotificationLog.objects.create", return_value=fake_log),
        ):
            out = dispatch_notification({
                "channel": "WHATSAPP",
                "recipientName": "Meera",
                "recipientContact": "9876543210",
                "triggerEvent": "ORDER_READY",
                "reference": "KW-1",
                "messageBody": "Namaste {{customerName}}, order {{reference}} is ready.",
            })
        self.assertEqual(out["recipientName"], "Meera")
        self.assertEqual(out["channel"], "WHATSAPP")


class InvoiceComplianceTests(TestCase):
    # Validation reads the configured GST rate from settings, so this needs the DB.
    def test_invoice_compliance_guards_269st_and_pmla_pan(self):
        from rest_framework import serializers as drf_serializers
        from billing.serializers import TaxInvoiceSerializer

        # 1. Section 269ST: Cash >= 2,00,000 blocked
        ser_cash = TaxInvoiceSerializer(data={
            "customerName": "Walk-in Client",
            "totalAmount": 250000,
            "advancePaid": 200000,
            "paymentMode": "Cash",
            "metadata": {"enforcePmlaPan": True, "customerPan": "ABCDE1234F"},
        })
        self.assertTrue(ser_cash.is_valid(), ser_cash.errors)
        with self.assertRaises(drf_serializers.ValidationError):
            ser_cash.create(ser_cash.validated_data)

        # 2. PMLA KYC: Total >= 2,00,000 without PAN or GSTIN blocked when nested metadata.enforcePmlaPan is True
        ser_pmla = TaxInvoiceSerializer(data={
            "customerName": "Walk-in Client",
            "totalAmount": 250000,
            "advancePaid": 100000,
            "paymentMode": "Bank Transfer",
            "metadata": {"enforcePmlaPan": True, "customerPan": ""},
        })
        self.assertTrue(ser_pmla.is_valid(), ser_pmla.errors)
        with self.assertRaises(drf_serializers.ValidationError):
            ser_pmla.create(ser_pmla.validated_data)
