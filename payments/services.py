"""Razorpay payment confirmation shared by the checkout callback and the webhook."""
import hashlib
import hmac
import logging
from decimal import Decimal

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from orders.models import Order
from orders.notifications import send_order_email

from .models import Payment

logger = logging.getLogger(__name__)

RAZORPAY_API = "https://api.razorpay.com/v1"


def hmac_ok(secret, message, signature):
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(signature))


def _history(order, status, label, by):
    order.status_history = [*(order.status_history or []), {
        "status": status,
        "label": label,
        "changed_at": timezone.now().isoformat(),
        "changed_by": by,
    }]


def confirm_order_payment(razorpay_order_id, payment_id, source, amount_paise=None, raw=None):
    """Record a captured Razorpay payment against its order, exactly once.

    Returns (order, outcome) where outcome is one of "confirmed",
    "already_recorded", "amount_mismatch", "paid_after_cancel" or "not_found".
    The order row is locked so the browser callback and the webhook can't
    both confirm (or double-record) the same payment.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(razorpay_order_id=razorpay_order_id).first()
        if order is None or not razorpay_order_id:
            return None, "not_found"

        if Payment.objects.filter(provider="razorpay", provider_payment_id=payment_id).exists():
            return order, "already_recorded"

        expected_paise = int((Decimal(order.total) * 100).to_integral_value())
        if amount_paise is not None and int(amount_paise) != expected_paise:
            Payment.objects.create(
                order=order, provider="razorpay", provider_order_id=razorpay_order_id,
                provider_payment_id=payment_id, status="amount_mismatch",
                amount=Decimal(int(amount_paise)) / 100, raw_response=raw or {},
            )
            logger.error("Razorpay amount mismatch on order %s: got %s, expected %s paise.",
                         order.number, amount_paise, expected_paise)
            return order, "amount_mismatch"

        if order.status == Order.Status.CANCELLED:
            # Money arrived for an order the customer already cancelled: keep a
            # record and flag it for a refund instead of reviving the order.
            Payment.objects.create(
                order=order, provider="razorpay", provider_order_id=razorpay_order_id,
                provider_payment_id=payment_id, status="paid_after_cancel",
                amount=order.total, raw_response=raw or {},
            )
            _history(order, order.status, "Payment received after cancellation - refund required", source)
            order.save(update_fields=["status_history", "updated_at"])
            logger.error("Razorpay payment %s captured for cancelled order %s; refund required.",
                         payment_id, order.number)
            return order, "paid_after_cancel"

        if order.status != Order.Status.PENDING_PAYMENT:
            return order, "already_recorded"

        order.status = Order.Status.CONFIRMED
        order.razorpay_payment_id = payment_id
        _history(order, Order.Status.CONFIRMED, "Confirmed", source)
        order.save(update_fields=["status", "razorpay_payment_id", "status_history", "updated_at"])
        Payment.objects.create(
            order=order, provider="razorpay", provider_order_id=razorpay_order_id,
            provider_payment_id=payment_id, status="success", amount=order.total,
            raw_response=raw or {"razorpay_order_id": razorpay_order_id, "razorpay_payment_id": payment_id},
        )
        transaction.on_commit(lambda: send_order_email(order, event="status"))
        return order, "confirmed"


def razorpay_order_has_payment(razorpay_order_id):
    """True if Razorpay holds an authorized or captured payment for the order,
    False if not, None if it could not be checked (API down / not configured)."""
    if not (settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET):
        return None
    try:
        response = requests.get(
            f"{RAZORPAY_API}/orders/{razorpay_order_id}/payments",
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            timeout=10,
        )
        response.raise_for_status()
        items = response.json().get("items") or []
    except (requests.RequestException, ValueError):
        logger.exception("Could not check Razorpay payments for %s.", razorpay_order_id)
        return None
    return any(item.get("status") in ("authorized", "captured") for item in items)
