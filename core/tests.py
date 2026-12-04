from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.test.client import RequestFactory
from django.urls import Resolver404, resolve

from core.services.access import MODULES, perms
from core.services.rates import parse_broadcast_feed, purity_rates
from core.services.settings import merge
from kalashwet_backend.middleware import AdminGateMiddleware, HealthCheckMiddleware


class V1RoutingTests(SimpleTestCase):
    def test_v1_erp_and_module_routes_resolve_directly_under_v1(self):
        expected_paths = [
            "/v1/access/me",
            "/v1/access/catalog",
            "/v1/access/roles",
            "/v1/settings",
            "/v1/rates",
            "/v1/rates/live",
            "/v1/system/audit",
            "/v1/designs",
            "/v1/custom",
            "/v1/manufacturing-orders",
            "/v1/manufacturing-orders/upload-image",
            "/v1/jobcards",
            "/v1/karigars",
            "/v1/ledgers",
            "/v1/upad",
            "/v1/billing",
            "/v1/inventory/overview",
            "/v1/operations",
            "/v1/operations/finance/summary",
            "/v1/rozmel",
            "/v1/expenses",
            "/v1/loans",
            "/v1/old-gold",
            "/v1/partners",
            "/v1/dashboard",
            "/v1/ca/overview",
            "/v1/profit-loss",
        ]
        for path in expected_paths:
            match = resolve(path)
            self.assertIsNotNone(match.func, f"Failed to resolve {path}")

    def test_legacy_v1_erp_prefix_removed(self):
        with self.assertRaises(Resolver404):
            resolve("/v1/erp/designs")

    def test_storefront_v1_routes_still_resolve(self):
        for path in ("/v1/products/", "/v1/categories/", "/v1/orders/", "/v1/me/"):
            match = resolve(path)
            self.assertIsNotNone(match.func)


class MiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_health_check_ping(self):
        middleware = HealthCheckMiddleware(lambda req: None)
        response = middleware.process_request(self.factory.get("/ping/"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"pong!")

    @override_settings(ADMIN_ENABLED=False, ADMIN_URL="admin/")
    def test_admin_gate_blocks_when_disabled(self):
        middleware = AdminGateMiddleware(lambda req: None)
        response = middleware.process_request(self.factory.get("/admin/"))
        self.assertEqual(response.status_code, 404)


class PostgreSQLConfigTests(SimpleTestCase):
    def test_database_backend_is_postgresql(self):
        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(settings.DEFAULT_AUTO_FIELD, "django.db.models.BigAutoField")
        self.assertNotIn("django_mongodb_backend", settings.INSTALLED_APPS)
        self.assertNotIn("erp_common", settings.INSTALLED_APPS)


class CorePureLogicTests(SimpleTestCase):
    def test_superuser_receives_all_module_permissions(self):
        class SuperUser:
            is_superuser = True
            email = "owner@kalashwet.com"

        user_perms = perms(SuperUser())
        for key, _ in MODULES:
            self.assertTrue(user_perms[key]["view"])
            self.assertTrue(user_perms[key]["manage"])

    def test_merge_and_purity_rates(self):
        merged = merge({"tax": {"gstRate": 3, "label": "GST"}}, {"tax": {"gstRate": 5}})
        self.assertEqual(merged, {"tax": {"gstRate": 5, "label": "GST"}})

        computed = purity_rates(10000, {}, {})
        self.assertEqual(computed["gold22k"], 9160)
        self.assertEqual(computed["gold18k"], 7500)
        self.assertEqual(computed["gold14k"], 5850)
        self.assertEqual(computed["gold10k"], 4170)

    def test_parse_broadcast_feed(self):
        sample = "GOLD 999 TODAY INCL GST 78500 78600\nSILVER FUT 92000 92100"
        parsed = parse_broadcast_feed(sample)
        self.assertEqual(parsed["gold24k"], round(78500 / settings.LIVE_RATE_PER_GRAM_DIVISOR))
        self.assertEqual(parsed["silver"], 92.0)

    def test_access_me_view_returns_top_level_fields_for_superuser(self):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from core.views import AccessCatalogView, AccessMeView

        class SuperUser:
            pk = 1
            email = "admin@kalashwet.com"
            name = "admin"
            is_authenticated = True
            is_staff = True
            is_superuser = True

        factory = APIRequestFactory()
        request = factory.get("/v1/access/me")
        force_authenticate(request, user=SuperUser())
        response = AccessMeView.as_view()(request)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["isSuperuser"])
        self.assertEqual(response.data["accessState"], "active")
        self.assertEqual(response.data["role"]["name"], "Central superuser")
        self.assertTrue(response.data["permissions"]["OVERVIEW"]["view"])

        cat_request = factory.get("/v1/access/catalog")
        force_authenticate(cat_request, user=SuperUser())
        cat_response = AccessCatalogView.as_view()(cat_request)
        self.assertEqual(cat_response.status_code, 200)
        self.assertIn("modules", cat_response.data)
        self.assertIn("roleLevels", cat_response.data)

    def test_non_superuser_cannot_mutate_master_roles(self):
        from unittest.mock import MagicMock, patch
        from rest_framework.test import APIRequestFactory, force_authenticate
        from core.views import SettingsOptionView

        class StaffUser:
            pk = 2
            email = "manager@kalashwet.com"
            is_authenticated = True
            is_staff = True
            is_superuser = False

        fake_assignment = MagicMock()
        fake_assignment.role.permissions = {"ERP_SETTINGS": {"view": True, "manage": True}}
        fake_qs = MagicMock()
        fake_qs.filter.return_value.first.return_value = fake_assignment

        factory = APIRequestFactory()
        request = factory.post("/v1/settings/access/roles", {"name": "Fake Role", "rank": 10}, format="json")
        force_authenticate(request, user=StaffUser())
        with patch("core.models.ERPRoleAssignment.objects.select_related", return_value=fake_qs):
            response = SettingsOptionView.as_view()(request, category="access", option_type="roles")
        self.assertEqual(response.status_code, 403)

    def test_dynamic_settings_branches_and_option_mutations(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from core.services.settings import CREATABLE_LISTS, _apply_dynamic_defaults, get_settings_data

        fake_record = SimpleNamespace(data={"jewellery": {"categories": ["Rings", "Bangles"]}}, gst_rate=3)
        with (
            patch("core.services.settings.get_settings_record", return_value=fake_record),
            patch("core.services.settings._master_roles_payload", return_value=[{"id": "mgr", "key": "mgr", "name": "Manager", "label": "Manager", "rank": 10}]),
        ):
            data = get_settings_data()

        for section, keys in (
            ("operations", ("paymentModes", "expenseCategories", "partyTypes", "courierPartners", "rozmelInwardCategories", "rozmelOutwardCategories")),
            ("billing", ("stateOptions", "otherChargePresets")),
            ("oldGold", ("purityPresets", "idProofTypes")),
            ("inventory", ("statusOptions", "bullionTypes", "locations")),
        ):
            self.assertIn(section, data)
            for key in keys:
                self.assertTrue(data[section].get(key), f"Expected non-empty {section}.{key}")

        self.assertEqual(data["jewellery"]["erpCategories"], ["Rings", "Bangles"])
        self.assertIn(("operations", "paymentModes"), CREATABLE_LISTS)
        self.assertIn(("operations", "courierPartners"), CREATABLE_LISTS)
        self.assertIn(("inventory", "bullionTypes"), CREATABLE_LISTS)
        seeded = _apply_dynamic_defaults({})
        self.assertTrue(seeded["operations"]["paymentModes"])

    def test_system_reset_routes_and_backup_unwrap(self):
        from core.services.system import TRANSACTIONAL_RESET_MODELS, _unwrap_backup_data
        from designs.models import CustomDesignRequest
        from inventory.models import DiamondLot, StoneAssortmentLog
        from karigar.models import PartyAccount, PartyLedgerEntry
        from orders.models import ManufacturingOrder
        from billing.models import TaxInvoice

        self.assertEqual(resolve("/v1/system/reset-all-data").view_name, "erp-system:erp-system-reset-all-data")
        self.assertEqual(resolve("/v1/system/reset-transactions").view_name, "erp-system:erp-system-reset")

        inner = {"orders": [{"pk": 1}]}
        self.assertEqual(_unwrap_backup_data({"data": inner}), inner)
        self.assertEqual(_unwrap_backup_data({"backupData": {"data": inner}}), inner)
        self.assertEqual(_unwrap_backup_data({"backupData": {"success": True, "data": {"data": inner}}}), inner)
        self.assertIsNone(_unwrap_backup_data({"invalid": True}))

        # Child tables must precede PROTECT/SET_NULL parent tables in reset order
        self.assertLess(TRANSACTIONAL_RESET_MODELS.index(StoneAssortmentLog), TRANSACTIONAL_RESET_MODELS.index(DiamondLot))
        self.assertLess(TRANSACTIONAL_RESET_MODELS.index(PartyLedgerEntry), TRANSACTIONAL_RESET_MODELS.index(PartyAccount))
        self.assertLess(TRANSACTIONAL_RESET_MODELS.index(TaxInvoice), TRANSACTIONAL_RESET_MODELS.index(ManufacturingOrder))
        self.assertIn(CustomDesignRequest, TRANSACTIONAL_RESET_MODELS)

        from kalashwet_backend.setting.debugtoolbar import DEBUG_TOOLBAR_CONFIG, show_toolbar

        rf = RequestFactory()
        with override_settings(DEBUG=True):
            self.assertFalse(show_toolbar(rf.get("/v1/system/backup")))
            self.assertTrue(show_toolbar(rf.get("/admin/")))
        self.assertFalse(DEBUG_TOOLBAR_CONFIG.get("PRETTIFY_SQL"))

    def test_save_live_rates_preserves_manual_benchmark(self):
        from decimal import Decimal
        from types import SimpleNamespace
        from unittest.mock import patch
        from core.services.rates import save_live_rates

        fake_record = SimpleNamespace(
            gold_24k=Decimal("13000.00"),
            gold_22k=Decimal("11960.00"),
            gold_18k=Decimal("9880.00"),
            gold_14k=Decimal("7670.00"),
            gold_10k=Decimal("5460.00"),
            silver=Decimal("160.00"),
            moissanite_per_carat=Decimal("4500.00"),
            lab_grown_per_carat=Decimal("15000.00"),
            natural_diamond_per_carat=Decimal("45000.00"),
            source="manual",
            source_row="",
            provider_rates={},
            extra_rates={"gold9k": 4940.0},
            last_updated=None,
            save=lambda: None,
        )
        parsed = {
            "gold24k": 13166,
            "silver": 163.26,
            "providerRates": {"gold999Today": {"bid": 131660}},
            "sourceRow": "GOLD 999 131660",
        }
        raw_save_live = getattr(save_live_rates, "__wrapped__", save_live_rates)
        with patch("core.services.rates.get_rates_record", return_value=fake_record):
            result = raw_save_live(parsed)

        self.assertEqual(result["gold24k"], 13000.0)
        self.assertEqual(result["silver"], 160.0)
        self.assertEqual(result["source"], "manual")
        self.assertEqual(result["marketFeed"]["gold24k"], 13166)
        self.assertEqual(result["marketFeed"]["silver"], 163.26)
