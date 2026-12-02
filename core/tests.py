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
