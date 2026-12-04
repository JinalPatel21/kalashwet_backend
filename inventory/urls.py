from django.urls import path
from .views import (InventoryStockView, InventoryStockDetailView, InventoryStatusView, InventoryOverviewView,
                    AvailableResourcesView, InventoryCountView, InventoryScanView, InventoryBulkScanView,
                    InventoryFinishView, ClearInventoryView, DiamondCertificateView, DiamondCertificateDetailView,
                    StoneAssortmentView)
urlpatterns=[
 path("overview",InventoryOverviewView.as_view()),
 path("available-resources",AvailableResourcesView.as_view()),
 path("count-session",InventoryCountView.as_view()),
 path("count-session/<str:pk>/scan",InventoryScanView.as_view()),
 path("count-session/<str:pk>/bulk-scan",InventoryBulkScanView.as_view()),
 path("count-session/<str:pk>/finish",InventoryFinishView.as_view()),
 path("clear-all",ClearInventoryView.as_view()),
 path("certificates",DiamondCertificateView.as_view()),
 path("certificates/<str:pk>",DiamondCertificateDetailView.as_view()),
 path("assortments",StoneAssortmentView.as_view()),
 path("jewellery",InventoryStockView.as_view(category="jewellery")),
 path("jewellery/<str:pk>/status",InventoryStatusView.as_view(category="jewellery")),
 path("jewellery/<str:pk>",InventoryStockDetailView.as_view(category="jewellery")),
 path("bullion",InventoryStockView.as_view(category="bullion")),
 path("bullion/<str:pk>",InventoryStockDetailView.as_view(category="bullion")),
 path("diamonds",InventoryStockView.as_view(category="diamonds")),
 path("diamonds/<str:pk>",InventoryStockDetailView.as_view(category="diamonds")),
]
