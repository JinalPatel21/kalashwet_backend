import json
import logging

from django.conf import settings
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from orders.models import Order
from orders.serializer import OrderSerializer

from .services import confirm_order_payment, hmac_ok

logger = logging.getLogger(__name__)


class RazorpayVerifyView(APIView):
    """Browser callback after Razorpay Checkout succeeds (authenticated or guest order)."""
    permission_classes = [AllowAny]

    def post(self, request):
        from orders.views import verify_guest_order_token

        order_id = request.data.get('order_id')
        payment_id = request.data.get('razorpay_payment_id')
        razorpay_order_id = request.data.get('razorpay_order_id')
        signature = request.data.get('razorpay_signature')
        guest_token = str(request.data.get('guest_token') or request.headers.get('X-Guest-Token') or '').strip()

        if not str(order_id or '').isdigit():
            return Response({'detail': 'Order not found.'}, status=status.HTTP_404_NOT_FOUND)
        if request.user and request.user.is_authenticated:
            order = Order.objects.filter(pk=order_id, user=request.user).first()
        elif verify_guest_order_token(guest_token, order_id):
            order = Order.objects.filter(pk=order_id, user__isnull=True).first()
        else:
            return Response({'detail': 'Authentication credentials were not provided.'}, status=status.HTTP_401_UNAUTHORIZED)
        if not order:
            return Response({'detail': 'Order not found.'}, status=status.HTTP_404_NOT_FOUND)
        if not payment_id or not razorpay_order_id or razorpay_order_id != order.razorpay_order_id:
            return Response({'detail': 'Payment verification failed.'}, status=status.HTTP_400_BAD_REQUEST)

        message = f'{razorpay_order_id}|{payment_id}'.encode()
        if not hmac_ok(settings.RAZORPAY_KEY_SECRET, message, signature):
            return Response({'detail': 'Payment verification failed.'}, status=status.HTTP_400_BAD_REQUEST)

        order, outcome = confirm_order_payment(razorpay_order_id, payment_id, source='Payment confirmation')
        if outcome in ('confirmed', 'already_recorded') and order.razorpay_payment_id == payment_id:
            return Response(OrderSerializer(order).data)
        if outcome == 'paid_after_cancel':
            return Response({'detail': 'This order was cancelled before payment completed. '
                                       'Your payment has been recorded and will be refunded.'},
                            status=status.HTTP_409_CONFLICT)
        return Response({'detail': 'Order is not awaiting payment.'}, status=status.HTTP_409_CONFLICT)


class RazorpayWebhookView(APIView):
    """POST /v1/payments/razorpay/webhook/ - server-to-server payment events.

    Confirms orders even when the customer closes the tab before the browser
    callback runs. Authenticated by the X-Razorpay-Signature HMAC of the raw
    body using RAZORPAY_WEBHOOK_SECRET (set in the Razorpay dashboard).
    Subscribe to `payment.captured` and `order.paid`.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        body = request.body
        if not hmac_ok(settings.RAZORPAY_WEBHOOK_SECRET, body, request.headers.get('X-Razorpay-Signature')):
            return Response({'detail': 'Invalid signature.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            event = json.loads(body)
        except ValueError:
            return Response({'detail': 'Invalid JSON.'}, status=status.HTTP_400_BAD_REQUEST)

        if event.get('event') not in ('payment.captured', 'order.paid'):
            return Response({'status': 'ignored'})

        payment = ((event.get('payload') or {}).get('payment') or {}).get('entity') or {}
        payment_id = payment.get('id')
        razorpay_order_id = payment.get('order_id')
        if not payment_id or not razorpay_order_id:
            return Response({'status': 'ignored'})

        _, outcome = confirm_order_payment(
            razorpay_order_id, payment_id, source='Razorpay webhook',
            amount_paise=payment.get('amount'), raw=payment,
        )
        if outcome == 'not_found':
            logger.warning('Razorpay webhook for unknown order %s (payment %s).', razorpay_order_id, payment_id)
        # Always 200 for a correctly signed event so Razorpay doesn't retry
        # outcomes that a retry can't change.
        return Response({'status': outcome})
