from django.urls import path
from .views import (
    CancelOrderView,
    ERPOrdersView,
    JobCardStageView,
    JobCardsView,
    OrderDetailView,
    CartQuoteView,
    OrderListCreateView,
    TrackOrderView,
    UploadImageView,
)
from .workshop_views import (
    CastingTreeDetailView,
    CastingTreeListCreateView,
    WorkshopRecoveryListCreateView,
)

erp_urlpatterns = [
    path('', ERPOrdersView.as_view()),
    path('casting-trees', CastingTreeListCreateView.as_view()),
    path('casting-trees/<str:pk>', CastingTreeDetailView.as_view()),
    path('workshop-recovery', WorkshopRecoveryListCreateView.as_view()),
    path('upload-image', UploadImageView.as_view()),
    path('<str:pk>/status', ERPOrdersView.as_view(action='status')),
    path('<str:pk>/issue-factory', ERPOrdersView.as_view(action='issue-factory')),
    path('<str:pk>/receive-factory', ERPOrdersView.as_view(action='receive-factory')),
    path('<str:pk>/inward-stock', ERPOrdersView.as_view(action='inward-stock')),
    path('<str:pk>/deliver', ERPOrdersView.as_view(action='deliver')),
    path('<str:pk>/email-customer', ERPOrdersView.as_view(action='email-customer')),
    path('<str:pk>/ship', ERPOrdersView.as_view(action='ship')),
    path('<str:pk>/generate-invoice', ERPOrdersView.as_view(action='generate-invoice')),
    path('<str:pk>/collect-payment', ERPOrdersView.as_view(action='collect-payment')),
    path('<str:pk>/record-gold-due', ERPOrdersView.as_view(action='record-gold-due')),
    path('<str:pk>/history', ERPOrdersView.as_view(action='history')),
    path('<str:pk>', ERPOrdersView.as_view()),
]

jobcards_urlpatterns = [
    path('', JobCardsView.as_view()),
    path('<str:pk>/stage', JobCardStageView.as_view()),
]

urlpatterns = [
    path('cart/quote/', CartQuoteView.as_view(), name='cart-quote'),
    path('orders/', OrderListCreateView.as_view(), name='order-list-create'),
    path('orders/track/', TrackOrderView.as_view(), name='order-track'),
    path('orders/<str:pk>/cancel/', CancelOrderView.as_view(), name='order-cancel'),
    path('orders/<str:pk>/', OrderDetailView.as_view(), name='order-detail'),
]
