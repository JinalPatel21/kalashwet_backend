from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import BusinessLoan, Expense
from accounting.services.loans import LOAN_INTEREST_CATEGORY, LOAN_PRINCIPAL_CATEGORY, record_loan_emi, split_emi
from core.models import ERPRole, ERPRoleAssignment
from reports.services.dashboard import build_profit_loss
from user.models import User
from user.phones import normalize_mobile


def staff_client(email, permissions):
    role = ERPRole.objects.create(key=f"r-{email}", name="R", rank=10, permissions=permissions)
    user = User.objects.create_user(email=email, name="S", password="x-Strong-Pass-123", is_staff=True)
    ERPRoleAssignment.objects.create(email=email, role=role)
    client = APIClient()
    client.force_authenticate(user)
    return client


class RegistrationTests(TestCase):
    def setUp(self):
        cache.clear()  # throttle counters
        self.client = APIClient()

    def register(self, **data):
        body = {"first_name": "Asha", "password": "Gold-Ring-2026!", **data}
        return self.client.post("/v1/auth/register/", body, format="json")

    def test_phone_normalisation(self):
        for raw in ("+91 98765 43210", "098765-43210", "919876543210", "9876543210"):
            self.assertEqual(normalize_mobile(raw), "9876543210")
        self.assertIsNone(normalize_mobile("12345"))
        self.assertIsNone(normalize_mobile("5876543210"))

    def test_duplicates_by_case_and_phone_format_rejected(self):
        self.assertEqual(self.register(email="Asha@Example.com", phone="+91 98765 43210").status_code, 201)
        user = User.objects.get()
        self.assertEqual((user.email, user.phone), ("asha@example.com", "9876543210"))
        self.assertEqual(self.register(email="ASHA@example.com").status_code, 400)
        self.assertEqual(self.register(phone="09876543210").status_code, 400)
        login = self.client.post("/v1/auth/login/", {"username": "+91 98765 43210", "password": "Gold-Ring-2026!"}, format="json")
        self.assertEqual(login.status_code, 200)

    def test_weak_password_and_bad_phone_rejected(self):
        self.assertIn("password", self.register(email="a@b.com", password="123456").data)
        self.assertIn("phone", self.register(phone="12345").data)

    def test_register_is_throttled(self):
        codes = [self.register(email=f"u{i}@kw.test").status_code for i in range(12)]
        self.assertIn(429, codes)

    def test_refresh_endpoint_is_throttled_view(self):
        from django.urls import resolve
        self.assertEqual(resolve("/v1/auth/refresh/").func.view_class.throttle_scope, "token_refresh")


class StorefrontAdminPermissionTests(TestCase):
    def test_plain_staff_denied_storefront_admin(self):
        client = staff_client("clerk@kw.test", {"KARIGAR": {"view": True, "manage": True}})
        for url in ("/v1/admin/orders/", "/v1/admin/coupons/", "/v1/admin/dashboard/", "/v1/admin/inventory/"):
            self.assertEqual(client.get(url).status_code, 403, url)
        self.assertEqual(client.post("/v1/admin/metal-rates/", {"purity": "22K", "rate_per_gram": 1}, format="json").status_code, 403)
        self.assertEqual(client.patch("/v1/shipping-settings/", {"shipping_fee": 0}, format="json").status_code, 403)

    def test_module_permissions_grant_matching_endpoints(self):
        store = staff_client("store@kw.test", {"STOREFRONT": {"view": True, "manage": False}})
        self.assertEqual(store.get("/v1/admin/orders/").status_code, 200)
        self.assertEqual(store.post("/v1/admin/coupons/", {}, format="json").status_code, 403)  # view only
        self.assertEqual(store.get("/v1/admin/inventory/").status_code, 403)
        stock = staff_client("stock@kw.test", {"INVENTORY": {"view": True, "manage": True}})
        self.assertEqual(stock.get("/v1/admin/inventory/").status_code, 200)

    def test_wildcard_grants_all_modules(self):
        client = staff_client("all@kw.test", {"*": {"view": True, "manage": True}})
        self.assertEqual(client.get("/v1/admin/orders/").status_code, 200)

    def test_customer_denied(self):
        user = User.objects.create_user(email="cust@kw.test", name="C", password="x-Strong-Pass-123")
        client = APIClient()
        client.force_authenticate(user)
        self.assertEqual(client.get("/v1/admin/orders/").status_code, 403)


class LoanEmiTests(TestCase):
    def loan(self, **kw):
        defaults = dict(bank_or_lender="SBI", interest_rate_percent=Decimal("12"), tenure_months=12,
                        remaining_emis=12, monthly_emi_amount=Decimal("8885"),
                        outstanding_principal=Decimal("100000"))
        defaults.update(kw)
        return BusinessLoan.objects.create(**defaults)

    def test_split_uses_reducing_balance(self):
        # 1% a month on 1,00,000 = 1,000 interest; the rest is principal.
        self.assertEqual(split_emi(100000, 12, 8885), (Decimal("1000.00"), Decimal("7885.00")))
        self.assertEqual(split_emi(5000, 12, 8885), (Decimal("50.00"), Decimal("5000")))  # final payment
        self.assertEqual(split_emi(100000, 0, 8885), (Decimal("0.00"), Decimal("8885")))

    def test_emi_updates_balance_and_books_interest_and_principal(self):
        loan = self.loan()
        record_loan_emi(loan.pk, {})
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_principal, Decimal("92115.00"))
        rows = {e.category: e.amount for e in Expense.objects.all()}
        self.assertEqual(rows, {LOAN_INTEREST_CATEGORY: Decimal("1000.00"), LOAN_PRINCIPAL_CATEGORY: Decimal("7885.00")})

    def test_twelve_emis_close_the_loan(self):
        loan = self.loan()
        for _ in range(12):
            record_loan_emi(loan.pk, {})
        loan.refresh_from_db()
        self.assertEqual(loan.status, "CLOSED")
        self.assertEqual(loan.outstanding_principal, Decimal("0.00"))

    def test_profit_counts_interest_not_principal(self):
        record_loan_emi(self.loan().pk, {})
        pnl = build_profit_loss()
        text = repr(pnl)
        self.assertIn("1000.0", text)
        flat = {}
        def walk(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k == "operatingExpenses" and isinstance(v, (int, float)):
                        flat.setdefault(k, v)
                    walk(v)
        walk(pnl)
        self.assertEqual(flat["operatingExpenses"], 1000.0)

    def test_zero_amount_rejected(self):
        loan = self.loan()
        with self.assertRaises(ValueError):
            record_loan_emi(loan.pk, {"paidAmount": 0})
