from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from catalog.models import Category, Product, Variant
from pricing.models import MetalRate
from user.models import User


class CartQuoteTests(TestCase):
    def setUp(self):
        category = Category.objects.create(slug="rings", name="Rings")
        self.product = Product.objects.create(slug="band", name="Band", category=category)
        self.variant = Variant.objects.create(product=self.product, sku="B-22", purity="22K",
                                              gross_weight=Decimal("2"), net_weight=Decimal("2"),
                                              making_pct=Decimal("10"))
        self.rate = MetalRate.objects.create(purity="22K", rate_per_gram=Decimal("9000"))
        self.client = APIClient()

    def quote(self, ids):
        return self.client.post("/v1/cart/quote/", {"variant_ids": ids}, format="json")

    def test_quotes_current_price_and_follows_rate_changes(self):
        # 2g x 9000 = 18000 + 10% making = 19800, +3% GST = 20394
        first = self.quote([str(self.variant.pk)])
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["items"][0]["unit_price"], 20394)
        self.rate.rate_per_gram = Decimal("9500")
        self.rate.save()
        self.assertGreater(self.quote([str(self.variant.pk)]).data["items"][0]["unit_price"], 20394)

    def test_unknown_inactive_and_out_of_stock(self):
        self.variant.in_stock = False
        self.variant.save()
        items = self.quote([str(self.variant.pk), "999999", "abc"]).data["items"]
        self.assertEqual((items[0]["available"], items[0]["in_stock"]), (True, False))
        self.assertFalse(items[1]["available"])
        self.assertFalse(items[2]["available"])
        self.product.is_active = False
        self.product.save()
        self.assertFalse(self.quote([str(self.variant.pk)]).data["items"][0]["available"])

    def test_rejects_bad_payloads(self):
        self.assertEqual(self.quote("1").status_code, 400)
        self.assertEqual(self.quote([str(i) for i in range(51)]).status_code, 400)

    def test_order_create_rejects_bad_ids_and_inactive_products(self):
        user = User.objects.create_user(email="c@kw.test", name="C", password="x-Strong-Pass-123")
        self.client.force_authenticate(user)
        address = {"full_name": "C", "phone": "9876543210", "line1": "x", "city": "y", "state": "Gujarat", "pincode": "395001"}
        bad = self.client.post("/v1/orders/", {"items": [{"variant_id": "abc", "quantity": "two"}],
                                               "shipping_address": address, "payment_method": "cod"}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.product.is_active = False
        self.product.save()
        inactive = self.client.post("/v1/orders/", {"items": [{"variant_id": str(self.variant.pk), "quantity": 1}],
                                                    "shipping_address": address, "payment_method": "cod"}, format="json")
        self.assertEqual(inactive.status_code, 400)


class ProductPriceSortTests(TestCase):
    def test_price_ordering_both_directions(self):
        category = Category.objects.create(slug="rings", name="Rings")
        MetalRate.objects.create(purity="22K", rate_per_gram=Decimal("9000"))
        for slug, grams in (("mid", "3"), ("cheap", "1"), ("dear", "5")):
            product = Product.objects.create(slug=slug, name=slug, category=category)
            Variant.objects.create(product=product, sku=slug, purity="22K",
                                   gross_weight=Decimal(grams), net_weight=Decimal(grams))
        client = APIClient()

        def slugs(ordering):
            response = client.get("/v1/products/", {"ordering": ordering})
            self.assertEqual(response.status_code, 200)
            rows = response.data["results"] if isinstance(response.data, dict) else response.data
            return [row["slug"] for row in rows]

        self.assertEqual(slugs("price"), ["cheap", "mid", "dear"])
        self.assertEqual(slugs("-price"), ["dear", "mid", "cheap"])
        # combined with the price filter
        self.assertEqual(client.get("/v1/products/", {"ordering": "price", "min_price": "20000"}).status_code, 200)


class MetalRateMemoTests(TestCase):
    def test_memo_reuses_lookups_and_sees_updates(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from pricing.services import get_metal_rate, metal_rate_memo

        rate = MetalRate.objects.create(purity="22K", rate_per_gram=Decimal("9000"))
        with metal_rate_memo():
            with CaptureQueriesContext(connection) as ctx:
                for _ in range(5):
                    get_metal_rate("22K")
            self.assertEqual(len(ctx.captured_queries), 1)
            rate.rate_per_gram = Decimal("9100")
            rate.save()
            self.assertEqual(get_metal_rate("22K"), Decimal("9100"))

    def test_product_list_queries_do_not_grow_per_product(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        category = Category.objects.create(slug="rings", name="Rings")
        MetalRate.objects.create(purity="22K", rate_per_gram=Decimal("9000"))
        client = APIClient()

        def add(n, tag):
            for i in range(n):
                p = Product.objects.create(slug=f"{tag}{i}", name="P", category=category)
                for purity in ("22K", "18K"):
                    Variant.objects.create(product=p, sku=f"{tag}{i}{purity}", purity=purity,
                                           gross_weight=Decimal("2"), net_weight=Decimal("2"))

        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(client.get("/v1/products/").status_code, 200)
            return len(ctx.captured_queries)

        add(3, "a")
        few = count()
        add(6, "b")
        self.assertEqual(count(), few)
