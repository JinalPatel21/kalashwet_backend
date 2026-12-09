from django.urls import path
from .views import (
    BillingView, CustomerDuesView, InvoiceDetailView, InvoiceActionView, InvoiceCancelView, EstimateView,
    QuotationsView, QuotationDetailView, QuotationConversionView, StorefrontToInvoiceView,
)
urlpatterns=[
 path("",BillingView.as_view()),
 path("estimate",EstimateView.as_view()),
 path("dues",CustomerDuesView.as_view()),
 path("dues/remind",CustomerDuesView.as_view(action="remind")),
 path("dues/follow-up",CustomerDuesView.as_view(action="follow-up")),
 path("dues/collect",CustomerDuesView.as_view(action="collect")),
 path("dues/cheque-bounce",CustomerDuesView.as_view(action="cheque-bounce")),
 path("from-storefront/<str:pk>",StorefrontToInvoiceView.as_view()),
 path("quotations/all",QuotationsView.as_view()),
 path("quotations",QuotationsView.as_view()),
 path("quotations/<str:pk>/convert",QuotationConversionView.as_view(action="convert")),
 path("quotations/<str:pk>/convert-to-order",QuotationConversionView.as_view(action="convert-to-order")),
 path("quotations/<str:pk>",QuotationDetailView.as_view()),
 path("<str:pk>/cancel",InvoiceCancelView.as_view()),
 path("<str:pk>/refund",InvoiceActionView.as_view(action="refund")),
 path("<str:pk>/shipment",InvoiceActionView.as_view(action="shipment")),
 path("<str:pk>",InvoiceDetailView.as_view()),
]
