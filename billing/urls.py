from django.urls import path
from .views import (
    BillingView, InvoiceDetailView, InvoiceActionView, EstimateView,
    QuotationsView, QuotationDetailView, QuotationConversionView, StorefrontToInvoiceView,
)
urlpatterns=[
 path("",BillingView.as_view()),
 path("estimate",EstimateView.as_view()),
 path("from-storefront/<str:pk>",StorefrontToInvoiceView.as_view()),
 path("quotations/all",QuotationsView.as_view()),
 path("quotations",QuotationsView.as_view()),
 path("quotations/<str:pk>/convert",QuotationConversionView.as_view(action="convert")),
 path("quotations/<str:pk>/convert-to-order",QuotationConversionView.as_view(action="convert-to-order")),
 path("quotations/<str:pk>",QuotationDetailView.as_view()),
 path("<str:pk>/refund",InvoiceActionView.as_view(action="refund")),
 path("<str:pk>/shipment",InvoiceActionView.as_view(action="shipment")),
 path("<str:pk>",InvoiceDetailView.as_view()),
]
