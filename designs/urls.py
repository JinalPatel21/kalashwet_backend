from django.urls import path
from designs.views import CustomRequestsView, DesignDetailView, DesignsView

urlpatterns = [
    path("", DesignsView.as_view(), name="design-list-create"),
    path("<str:pk>", DesignDetailView.as_view(), name="design-detail"),
]

custom_urlpatterns = [
    path("", CustomRequestsView.as_view(), name="custom-request-list-create"),
]
