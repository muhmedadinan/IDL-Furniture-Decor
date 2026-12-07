from django.urls import path

from .views import (
    AdminCategoryDetailAPIView,
    AdminCategoryListCreateAPIView,
    AdminProductDetailAPIView,
    AdminProductImageDetailAPIView,
    AdminProductImageListAPIView,
    AdminProductListAPIView,
)


urlpatterns = [
    path('products/', AdminProductListAPIView.as_view(), name='admin-product-list'),
    path('products/<int:product_id>/images/<int:image_id>/', AdminProductImageDetailAPIView.as_view(), name='admin-product-image-detail'),
    path('products/<int:product_id>/images/', AdminProductImageListAPIView.as_view(), name='admin-product-image-list'),
    path('products/<int:product_id>/', AdminProductDetailAPIView.as_view(), name='admin-product-detail'),
    path('categories/', AdminCategoryListCreateAPIView.as_view(), name='admin-category-list-create'),
    path('categories/<int:category_id>/', AdminCategoryDetailAPIView.as_view(), name='admin-category-detail'),
]
