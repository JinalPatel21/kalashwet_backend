from django.urls import path
from accounting.action_views import LoanEmiView
from accounting.views import (
    ExpenseDetailView, ExpensesView,
    LoanDetailView, LoansView,
    OldGoldView, PartnersView, RefiningBatchView,
    RozmelEntryDetailView, RozmelEntryView, RozmelView,
)

expenses_urlpatterns = [
    path("", ExpensesView.as_view(), name="expense-list-create"),
    path("<str:pk>", ExpenseDetailView.as_view(), name="expense-detail"),
]

loans_urlpatterns = [
    path("", LoansView.as_view(), name="loan-list-create"),
    path("<str:pk>/pay-emi", LoanEmiView.as_view(), name="loan-pay-emi"),
    path("<str:pk>", LoanDetailView.as_view(), name="loan-detail"),
]

old_gold_urlpatterns = [
    path("", OldGoldView.as_view(), name="old-gold-list-create"),
    path("refining", RefiningBatchView.as_view(), name="old-gold-refining"),
    path("refining/<str:pk>/inward", RefiningBatchView.as_view(action="inward"), name="old-gold-refining-inward"),
    path("<str:pk>", OldGoldView.as_view(), name="old-gold-detail"),
]

partners_urlpatterns = [
    path("", PartnersView.as_view(), name="partners-dashboard"),
    path("config", PartnersView.as_view(), name="partners-config"),
    path("transaction", PartnersView.as_view(), name="partners-transaction-create"),
    path("transaction/<str:pk>/transfer-to-company", PartnersView.as_view(action="transfer-to-company"), name="partners-transfer"),
    path("transaction/<str:pk>", PartnersView.as_view(), name="partners-transaction-detail"),
]

rozmel_urlpatterns = [
    path("", RozmelView.as_view(), name="rozmel-summary"),
    path("entry", RozmelEntryView.as_view(), name="rozmel-entry-list-create"),
    path("entry/<str:pk>", RozmelEntryDetailView.as_view(), name="rozmel-entry-detail"),
]
