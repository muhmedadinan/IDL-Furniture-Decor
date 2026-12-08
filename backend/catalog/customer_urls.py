from django.urls import path

from .views import (
    CustomerCategoryListAPIView,
    CustomerProductDetailAPIView,
    CustomerProductListAPIView,
)


urlpatterns = [
    path('categories/', CustomerCategoryListAPIView.as_view(), name='customer-category-list'),
    path('<slug:slug>/', CustomerProductDetailAPIView.as_view(), name='customer-product-detail'),
    path('', CustomerProductListAPIView.as_view(), name='customer-product-list'),
]
