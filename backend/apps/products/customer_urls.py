from django.urls import path

from .views import (
    CustomerProductDetailAPIView,
    CustomerProductListAPIView,
)


urlpatterns = [
    path('<slug:slug>/', CustomerProductDetailAPIView.as_view(), name='customer-product-detail'),
    path('', CustomerProductListAPIView.as_view(), name='customer-product-list'),
]
