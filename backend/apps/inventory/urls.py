from django.urls import path

from .views import AdminInventoryListAPIView


urlpatterns = [
    path('inventory/', AdminInventoryListAPIView.as_view(), name='admin-inventory-list'),
]
