from django.urls import path
from .views import RazorpayVerifyView, RazorpayWebhookView

urlpatterns = [
    path('payments/razorpay/verify/', RazorpayVerifyView.as_view(), name='razorpay-verify'),
    path('payments/razorpay/webhook/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
]
