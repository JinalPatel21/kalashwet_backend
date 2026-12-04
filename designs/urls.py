from django.urls import path
from designs.views import CustomRequestCadReviewView, CustomRequestsView, DesignDetailView, DesignsView, PublicCadApprovalView

urlpatterns = [
    path("", DesignsView.as_view(), name="design-list-create"),
    path("<str:pk>", DesignDetailView.as_view(), name="design-detail"),
]

custom_urlpatterns = [
    path("", CustomRequestsView.as_view(), name="custom-request-list-create"),
    path("public/cad/<str:token>", PublicCadApprovalView.as_view(), name="custom-public-cad"),
    path("<str:pk>/cad-review", CustomRequestCadReviewView.as_view(), name="custom-request-cad-review"),
]
