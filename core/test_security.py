"""Regression tests for the critical access-control and data-safety fixes."""
import hashlib
import hmac
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import ERPRole, ERPRoleAssignment
from core.services.access import save_access_control
from core.services.system import BACKUP_MODELS, restore_backup_payload, write_backup_file
from orders.models import Order
from user.models import Role, RolePermission, User


def _staff(email, role=None, superuser=False):
    user = User.objects.create_user(
        email=email, name=email, password="x-Strong-Pass-123", is_staff=True, is_superuser=superuser,
    )
    if role is not None:
        ERPRoleAssignment.objects.create(email=email, role=role)
    return user


class AccessControlEscalationTests(TestCase):
    def setUp(self):
        self.sub_admin = ERPRole.objects.create(key="sub-admin", name="Sub Admin", rank=80, permissions={})
        self.admin = ERPRole.objects.create(key="admin", name="Admin", rank=50, permissions={})
        self.basic = ERPRole.objects.create(key="user", name="User", rank=10, permissions={})
        ERPRoleAssignment.objects.create(email="admin@kw.test", role=self.admin)
        ERPRoleAssignment.objects.create(email="boss@kw.test", role=self.sub_admin)
        ERPRoleAssignment.objects.create(email="clerk@kw.test", role=self.basic)

    def _role_of(self, email):
        row = ERPRoleAssignment.objects.filter(email=email).select_related("role").first()
        return row.role.key if row else None

    def test_non_superuser_cannot_grant_equal_or_higher_roles(self):
        save_access_control(
            roles=[],
            assignments={
                "admin@kw.test": "sub-admin",   # self-promotion
                "new-admin@kw.test": "admin",   # grant own rank
                "new-clerk@kw.test": "user",    # legitimate
                "clerk@kw.test": "user",
            },
            actor_rank=50,
            is_superuser=False,
        )
        self.assertEqual(self._role_of("admin@kw.test"), "admin")
        self.assertIsNone(self._role_of("new-admin@kw.test"))
        self.assertEqual(self._role_of("new-clerk@kw.test"), "user")
        self.assertEqual(self._role_of("clerk@kw.test"), "user")

    def test_non_superuser_cannot_reassign_higher_ranked_holder(self):
        save_access_control(
            roles=[], assignments={"boss@kw.test": "user"}, actor_rank=50, is_superuser=False,
        )
        self.assertEqual(self._role_of("boss@kw.test"), "sub-admin")

    def test_superuser_can_assign_any_role(self):
        roles = [
            {"key": r.key, "name": r.name, "rank": r.rank, "permissions": {}}
            for r in (self.sub_admin, self.admin, self.basic)
        ]
        save_access_control(
            roles=roles, assignments={"clerk@kw.test": "sub-admin"}, actor_rank=100, is_superuser=True,
        )
        self.assertEqual(self._role_of("clerk@kw.test"), "sub-admin")


class SystemDataSafetyTests(TestCase):
    def setUp(self):
        audit_role = ERPRole.objects.create(
            key="auditor", name="Auditor", rank=50,
            permissions={"SYSTEM_AUDIT": {"view": True, "manage": True}},
        )
        self.client = APIClient()
        self.client.force_authenticate(_staff("auditor@kw.test", role=audit_role))

    def test_reset_requires_superuser(self):
        for path in ("/v1/system/reset-transactions", "/v1/system/reset-all-data"):
            self.assertEqual(self.client.post(path, {}, format="json").status_code, 403, path)

    def test_restore_requires_superuser(self):
        self.assertEqual(self.client.post("/v1/system/restore", {"data": {}}, format="json").status_code, 403)
        self.assertEqual(self.client.post("/v1/system/backup", {"data": {}}, format="json").status_code, 403)

    def test_partial_restore_is_rejected_and_wipes_nothing(self):
        role_count = ERPRole.objects.count()
        with self.assertRaises(ValueError):
            restore_backup_payload({"data": {"roles": []}})
        self.assertEqual(ERPRole.objects.count(), role_count)

    def test_complete_restore_is_accepted(self):
        payload = {"data": {key: [] for key, _ in BACKUP_MODELS}}
        result = restore_backup_payload(payload)
        self.assertIn("counts", result)

    def test_backup_files_are_written_outside_media(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(BACKUP_ROOT=Path(tmp) / "bk"):
            target = write_backup_file({"exportedAt": "2026-12-04T10:11:12.000Z", "data": {}})
            self.assertTrue(target.exists())
            self.assertEqual(target.parent, Path(tmp) / "bk")
        media_root = getattr(settings, "MEDIA_ROOT", None)
        if media_root:
            self.assertNotIn(Path(media_root).resolve(), Path(settings.BACKUP_ROOT).resolve().parents)


class UserTakeoverTests(TestCase):
    def setUp(self):
        role = Role.objects.create(role_name="User manager")
        RolePermission.objects.create(role=role, module="user", can_view=True, can_change=True, can_delete=True)
        self.manager = User.objects.create_user(email="mgr@kw.test", name="Mgr", password="x-Strong-Pass-123", role=role)
        self.superuser = User.objects.create_superuser(email="root@kw.test", password="x-Strong-Pass-123")
        self.staff = _staff("staff@kw.test")
        self.customer = User.objects.create_user(email="cust@kw.test", name="Cust", password="x-Strong-Pass-123")
        self.client = APIClient()
        self.client.force_authenticate(self.manager)

    def test_manager_cannot_change_superuser_or_staff_password(self):
        for target in (self.superuser, self.staff):
            response = self.client.patch(f"/v1/users/{target.pk}/", {"password": "hijacked-Pass-999"}, format="json")
            self.assertEqual(response.status_code, 404)
            target.refresh_from_db()
            self.assertFalse(target.check_password("hijacked-Pass-999"))

    def test_manager_cannot_delete_superuser(self):
        self.assertEqual(self.client.delete(f"/v1/users/{self.superuser.pk}/").status_code, 404)
        self.assertTrue(User.objects.filter(pk=self.superuser.pk).exists())

    def test_manager_can_still_manage_customers(self):
        response = self.client.patch(f"/v1/users/{self.customer.pk}/", {"first_name": "Asha"}, format="json")
        self.assertEqual(response.status_code, 200)

    def test_superuser_can_manage_staff(self):
        client = APIClient()
        client.force_authenticate(self.superuser)
        response = client.patch(f"/v1/users/{self.staff.pk}/", {"first_name": "Ravi"}, format="json")
        self.assertEqual(response.status_code, 200)


class RazorpayConfigTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="buyer@kw.test", name="Buyer", password="x-Strong-Pass-123")
        self.order = Order.objects.create(
            user=self.user, number="KWTEST0001", status=Order.Status.PENDING_PAYMENT,
            total=1000, razorpay_order_id="order_abc",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _verify(self, signature):
        return self.client.post("/v1/payments/razorpay/verify/", {
            "order_id": self.order.pk,
            "razorpay_order_id": "order_abc",
            "razorpay_payment_id": "pay_123",
            "razorpay_signature": signature,
        }, format="json")

    def test_settings_are_defined(self):
        self.assertTrue(hasattr(settings, "RAZORPAY_KEY_ID"))
        self.assertTrue(hasattr(settings, "RAZORPAY_KEY_SECRET"))

    @override_settings(RAZORPAY_KEY_SECRET="")
    def test_verify_without_secret_fails_cleanly(self):
        self.assertEqual(self._verify("anything").status_code, 400)

    @override_settings(RAZORPAY_KEY_ID="rzp_test", RAZORPAY_KEY_SECRET="test-secret")
    def test_verify_with_valid_signature_confirms_order(self):
        signature = hmac.new(b"test-secret", b"order_abc|pay_123", hashlib.sha256).hexdigest()
        self.assertEqual(self._verify(signature).status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)

    @override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="")
    def test_checkout_without_keys_returns_503_not_500(self):
        from unittest import mock
        from orders import views as order_views

        fake_variant = mock.MagicMock(pk=1, sku="SKU", in_stock=True)
        fake_variant.product.gallery.first.return_value = None
        fake_variant.product.images = []
        with mock.patch.object(order_views.Variant.objects, "filter") as vf, \
                mock.patch.object(order_views, "compute_variant_price", return_value=(1000, 1000, {})), \
                mock.patch.object(order_views, "get_shipping_fee", return_value=0):
            vf.return_value.first.return_value = fake_variant
            response = self.client.post("/v1/orders/", {
                "items": [{"variant_id": 1, "quantity": 1}],
                "shipping_address": {"full_name": "A"},
                "payment_method": "razorpay",
            }, format="json")
        self.assertEqual(response.status_code, 503)


class TokenLifetimeTests(TestCase):
    """Access tokens are short-lived; clients renew them via auth/refresh/."""

    def test_short_access_token_and_refresh_cycle(self):
        from datetime import timedelta

        self.assertLessEqual(settings.SIMPLE_JWT["ACCESS_TOKEN_LIFETIME"], timedelta(hours=1))
        User.objects.create_user(email="staff@kw.test", name="Staff", password="x-Strong-Pass-123", is_staff=True)
        client = APIClient()
        login = client.post("/v1/auth/login/", {"username": "staff@kw.test", "email": "staff@kw.test",
                                                "password": "x-Strong-Pass-123"}, format="json")
        self.assertEqual(login.status_code, 200, login.content)
        refreshed = client.post("/v1/auth/refresh/", {"refresh": login.data["refresh"]}, format="json")
        self.assertEqual(refreshed.status_code, 200, refreshed.content)
        self.assertIn("access", refreshed.data)
        self.assertIn("refresh", refreshed.data)  # rotated; clients store the new one
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {refreshed.data['access']}")
        self.assertEqual(client.get("/v1/me/").status_code, 200)
