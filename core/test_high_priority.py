"""Regression tests for the high-priority fixes: payments, rates, numbering,
ERP order workflow, invoicing, public passbook and uploads."""
import hashlib
import hmac
import io
import json
import tempfile
from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from billing.models import TaxInvoice
from billing.serializers import TaxInvoiceSerializer
from core.models import ERPRole, ERPRoleAssignment
from core.services.rates import update_manual_rates
from core.services.sequences import next_invoice_number, next_order_number
from crm.models import SavingSchemePlan, SchemeEnrollment
from inventory.models import BullionStock
from inventory.services import InsufficientStock, issue_bullion
from karigar.models import PartyLedgerEntry
from orders.models import JobCard, ManufacturingOrder, Order
from payments.models import Payment
from pricing.models import MetalRate
from pricing.services import get_metal_rate
from user.models import User

ALL_MODULES = ["ORDERS", "BILLING", "QUOTATION", "INVENTORY", "KARIGAR"]


def erp_client(email="ops@kw.test"):
    role = ERPRole.objects.create(
        key=f"ops-{email}", name="Ops", rank=50,
        permissions={key: {"view": True, "manage": True} for key in ALL_MODULES},
    )
    user = User.objects.create_user(email=email, name="Ops", password="x-Strong-Pass-123", is_staff=True)
    ERPRoleAssignment.objects.create(email=email, role=role)
    client = APIClient()
    client.force_authenticate(user)
    return client


class SequenceTests(TestCase):
    def test_order_numbers_are_unique_and_continue_after_existing(self):
        first = next_order_number()
        second = next_order_number()
        self.assertNotEqual(first, second)
        self.assertEqual(int(second[-4:]), int(first[-4:]) + 1)

    def test_order_numbers_never_reuse_legacy_random_numbers(self):
        head = next_order_number()[:8]
        Order.objects.create(number=f"{head}9876", total=1)
        # Sequence row already exists for today; seeding only happens on first
        # use, so simulate a fresh day by using a new head.
        from core.models import DocumentSequence
        DocumentSequence.objects.filter(key=f"order:{head}").delete()
        self.assertEqual(next_order_number(), f"{head}9877")

    def test_invoice_numbers_are_consecutive_and_seed_from_existing(self):
        TaxInvoice.objects.create(invoice_number="INV-KW-00007", total_amount=1)
        self.assertEqual(next_invoice_number("INV-KW"), "INV-KW-00008")
        self.assertEqual(next_invoice_number("INV-KW"), "INV-KW-00009")
        self.assertEqual(next_invoice_number("INV-FY27"), "INV-FY27-00001")

    def test_invoice_serializer_assigns_server_serial(self):
        first = TaxInvoiceSerializer(data={"customerName": "A", "totalAmount": 100, "invoiceNumber": "HACK-1"})
        first.is_valid(raise_exception=True)
        a = first.save()
        second = TaxInvoiceSerializer(data={"customerName": "B", "totalAmount": 100})
        second.is_valid(raise_exception=True)
        b = second.save()
        self.assertNotEqual(a.invoice_number, "HACK-1")
        self.assertEqual(int(b.invoice_number[-5:]), int(a.invoice_number[-5:]) + 1)


class RateSyncTests(TestCase):
    def test_erp_rate_update_reaches_storefront_prices(self):
        update_manual_rates({"gold24k": 13000, "gold22k": 12000, "gold18k": 9800})
        self.assertEqual(MetalRate.objects.get(purity="24K").rate_per_gram, Decimal("13000"))
        self.assertEqual(get_metal_rate("22K"), Decimal("12000"))
        self.assertEqual(get_metal_rate("18K"), Decimal("9800"))


@override_settings(RAZORPAY_KEY_ID="rzp_test", RAZORPAY_KEY_SECRET="key-secret", RAZORPAY_WEBHOOK_SECRET="hook-secret")
class RazorpayWebhookTests(TestCase):
    URL = "/v1/payments/razorpay/webhook/"

    def setUp(self):
        self.user = User.objects.create_user(email="buyer@kw.test", name="Buyer", password="x-Strong-Pass-123")
        self.order = Order.objects.create(
            user=self.user, number="KW2612040001", status=Order.Status.PENDING_PAYMENT,
            total=1500, payment_method="razorpay", razorpay_order_id="order_W1",
        )
        self.client = APIClient()

    def _post(self, amount=150000, payment_id="pay_W1", secret="hook-secret"):
        body = json.dumps({
            "event": "payment.captured",
            "payload": {"payment": {"entity": {"id": payment_id, "order_id": "order_W1", "amount": amount}}},
        }).encode()
        signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return self.client.generic("POST", self.URL, body, content_type="application/json",
                                   HTTP_X_RAZORPAY_SIGNATURE=signature)

    def test_webhook_confirms_order_once(self):
        self.assertEqual(self._post().json()["status"], "confirmed")
        self.assertEqual(self._post().json()["status"], "already_recorded")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.order.razorpay_payment_id, "pay_W1")
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_bad_signature_rejected(self):
        self.assertEqual(self._post(secret="wrong").status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING_PAYMENT)

    def test_amount_mismatch_does_not_confirm(self):
        self.assertEqual(self._post(amount=100).json()["status"], "amount_mismatch")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING_PAYMENT)

    def test_payment_for_cancelled_order_is_flagged_for_refund(self):
        self.order.status = Order.Status.CANCELLED
        self.order.save()
        self.assertEqual(self._post().json()["status"], "paid_after_cancel")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assertTrue(Payment.objects.filter(order=self.order, status="paid_after_cancel").exists())

    def test_browser_verify_after_webhook_is_success(self):
        self._post()
        client = APIClient()
        client.force_authenticate(self.user)
        signature = hmac.new(b"key-secret", b"order_W1|pay_W1", hashlib.sha256).hexdigest()
        response = client.post("/v1/payments/razorpay/verify/", {
            "order_id": self.order.pk, "razorpay_order_id": "order_W1",
            "razorpay_payment_id": "pay_W1", "razorpay_signature": signature,
        }, format="json")
        self.assertEqual(response.status_code, 200)

    def test_customer_cannot_cancel_when_razorpay_holds_payment(self):
        client = APIClient()
        client.force_authenticate(self.user)
        with mock.patch("payments.services.razorpay_order_has_payment", return_value=True):
            response = client.post(f"/v1/orders/{self.order.pk}/cancel/")
        self.assertEqual(response.status_code, 409)
        with mock.patch("payments.services.razorpay_order_has_payment", return_value=None):
            self.assertEqual(client.post(f"/v1/orders/{self.order.pk}/cancel/").status_code, 503)
        with mock.patch("payments.services.razorpay_order_has_payment", return_value=False):
            self.assertEqual(client.post(f"/v1/orders/{self.order.pk}/cancel/").status_code, 200)


class BullionIssueTests(TestCase):
    def test_issue_spans_lots_and_reduces_fine_weight_by_purity(self):
        a = BullionStock.objects.create(batch_number="A", weight_grams=Decimal("10"), fine_weight_grams=Decimal("9.16"))
        b = BullionStock.objects.create(batch_number="B", weight_grams=Decimal("10"), fine_weight_grams=Decimal("9.99"))
        issue_bullion(Decimal("15"))
        a.refresh_from_db(); b.refresh_from_db()
        self.assertEqual(a.weight_grams, Decimal("0"))
        self.assertEqual(a.status, "EXHAUSTED")
        self.assertEqual(b.weight_grams, Decimal("5"))
        self.assertEqual(b.fine_weight_grams, Decimal("4.995"))

    def test_insufficient_stock_deducts_nothing(self):
        lot = BullionStock.objects.create(batch_number="A", weight_grams=Decimal("5"), fine_weight_grams=Decimal("5"))
        with self.assertRaises(InsufficientStock):
            issue_bullion(Decimal("6"))
        lot.refresh_from_db()
        self.assertEqual(lot.weight_grams, Decimal("5"))


class ErpOrderWorkflowTests(TestCase):
    def setUp(self):
        self.client = erp_client()
        self.order = ManufacturingOrder.objects.create(order_number="KS-ORD-1", total_amount=10000, balance_due=10000)
        BullionStock.objects.create(batch_number="A", weight_grams=Decimal("20"), fine_weight_grams=Decimal("19.98"))

    def _act(self, action, body=None):
        return self.client.post(f"/v1/manufacturing-orders/{self.order.pk}/{action}", body or {}, format="json")

    def test_issue_factory_only_once(self):
        self.assertEqual(self._act("issue-factory", {"issuedGoldWeight": 5}).status_code, 200)
        self.assertEqual(self._act("issue-factory", {"issuedGoldWeight": 5}).status_code, 409)
        self.assertEqual(JobCard.objects.filter(order=self.order).count(), 1)
        self.assertEqual(BullionStock.objects.get().weight_grams, Decimal("15"))

    def test_issue_factory_insufficient_bullion_writes_nothing(self):
        self.assertEqual(self._act("issue-factory", {"issuedGoldWeight": 50}).status_code, 409)
        self.assertFalse(PartyLedgerEntry.objects.exists())
        self.assertFalse(JobCard.objects.exists())

    def test_receive_requires_issue(self):
        self.assertEqual(self._act("receive-factory", {"returnedGoldWeight": 4}).status_code, 409)

    def test_invoice_generated_once(self):
        first = self._act("generate-invoice")
        self.assertEqual(first.status_code, 200)
        second = self._act("generate-invoice")
        self.assertEqual(second.status_code, 409)
        self.assertEqual(TaxInvoice.objects.count(), 1)
        self.assertEqual(second.json()["invoice"]["invoiceNumber"], first.json()["invoice"]["invoiceNumber"])

    def test_inward_stock_only_once(self):
        self.assertEqual(self._act("inward-stock").status_code, 200)
        self.assertEqual(self._act("inward-stock").status_code, 409)

    def test_overpayment_rejected(self):
        self.assertEqual(self._act("collect-payment", {"amount": 20000}).status_code, 400)
        self.assertEqual(self._act("collect-payment", {"amount": 4000}).status_code, 200)

    def test_bad_numbers_are_400_not_500(self):
        self.assertEqual(self._act("issue-factory", {"issuedGoldWeight": "abc"}).status_code, 400)
        self.assertEqual(self._act("issue-factory", {"issuedGoldWeight": "nan"}).status_code, 400)
        self.assertFalse(JobCard.objects.exists())


class InvoicingTests(TestCase):
    def setUp(self):
        self.client = erp_client()

    def test_refunds_cannot_exceed_invoice_total_cumulatively(self):
        invoice = TaxInvoice.objects.create(invoice_number="INV-T-1", total_amount=1000)
        url = f"/v1/billing/{invoice.pk}/refund"
        self.assertEqual(self.client.post(url, {"amount": 600}, format="json").status_code, 200)
        self.assertEqual(self.client.post(url, {"amount": 600}, format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {"amount": 400}, format="json").status_code, 200)

    def _storefront_order(self, **kwargs):
        defaults = dict(number="KW2612040100", total=5000, subtotal=5000, payment_method="razorpay",
                        status=Order.Status.PENDING_PAYMENT, shipping_address={"full_name": "A"})
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_unpaid_online_order_invoiced_as_unpaid(self):
        order = self._storefront_order()
        response = self.client.post(f"/v1/billing/from-storefront/{order.pk}", {}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["data"]["paymentStatus"], "UNPAID")

    def test_verified_online_order_invoiced_as_paid(self):
        order = self._storefront_order(status=Order.Status.CONFIRMED, razorpay_payment_id="pay_1")
        response = self.client.post(f"/v1/billing/from-storefront/{order.pk}", {}, format="json")
        self.assertEqual(response.json()["data"]["paymentStatus"], "PAID")

    def test_cancelled_order_cannot_be_invoiced(self):
        order = self._storefront_order(status=Order.Status.CANCELLED)
        self.assertEqual(self.client.post(f"/v1/billing/from-storefront/{order.pk}", {}, format="json").status_code, 409)


class PublicPassbookTests(TestCase):
    URL = "/v1/crm/public/scheme-passbook"

    def setUp(self):
        plan = SavingSchemePlan.objects.create(code="GOLD11", name="Gold 11")
        SchemeEnrollment.objects.create(
            enrollment_number="SCH-001", plan=plan, customer_name="Asha",
            customer_phone="+91 98765 43210", start_date="2026-01-01",
        )
        self.client = APIClient()

    def test_phone_is_required(self):
        self.assertEqual(self.client.get(self.URL, {"enrollmentNumber": "SCH-001"}).status_code, 400)

    def test_wrong_phone_looks_like_not_found(self):
        response = self.client.get(self.URL, {"enrollmentNumber": "SCH-001", "phone": "9000003210"})
        self.assertEqual(response.status_code, 404)

    def test_full_phone_match_returns_passbook(self):
        response = self.client.get(self.URL, {"enrollmentNumber": "SCH-001", "phone": "9876543210"})
        self.assertEqual(response.status_code, 200)


class UploadTests(TestCase):
    URL = "/v1/manufacturing-orders/upload-image"

    def setUp(self):
        self.client = erp_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        override = override_settings(
            MEDIA_ROOT=self.tmp.name,
            STORAGES={"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                      "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}},
        )
        override.enable()
        self.addCleanup(override.disable)

    def test_html_disguised_as_image_is_rejected(self):
        upload = SimpleUploadedFile("photo.png", b"<script>alert(1)</script>", content_type="image/png")
        self.assertEqual(self.client.post(self.URL, {"image": upload}).status_code, 400)

    def test_real_image_is_stored_under_random_name(self):
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), "gold").save(buffer, format="PNG")
        upload = SimpleUploadedFile("../../evil name.html", buffer.getvalue(), content_type="text/html")
        response = self.client.post(self.URL, {"image": upload})
        self.assertEqual(response.status_code, 200)
        url = response.json()["imageUrl"]
        self.assertTrue(url.endswith(".png"))
        self.assertNotIn("evil", url)
