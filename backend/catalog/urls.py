from django.urls import path

from .views import (
    AdminCategoryDetailAPIView,
    AdminCategoryListCreateAPIView,
    AdminProductDetailAPIView,
    AdminProductImageDetailAPIView,
    AdminProductImageListAPIView,
    AdminProductListAPIView,
)
from .order_views import AdminCommerceConfigurationAPIView
from .admin_payment_views import AdminPaymentOrderDetailAPIView, AdminPaymentOrderListAPIView
from .razorpay_views import AdminRazorpayRefundAPIView


urlpatterns = [
    path('settings/shipping/', AdminCommerceConfigurationAPIView.as_view(), name='admin-shipping-configuration'),
    path('payments/razorpay/refunds/<int:refund_id>/submit/', AdminRazorpayRefundAPIView.as_view(), name='admin-razorpay-refund-submit'),
    path('payments/', AdminPaymentOrderListAPIView.as_view(), name='admin-payment-list'),
    path('payments/<int:order_id>/', AdminPaymentOrderDetailAPIView.as_view(), name='admin-payment-detail'),
    path('products/', AdminProductListAPIView.as_view(), name='admin-product-list'),
    path('products/<int:product_id>/images/<int:image_id>/', AdminProductImageDetailAPIView.as_view(), name='admin-product-image-detail'),
    path('products/<int:product_id>/images/', AdminProductImageListAPIView.as_view(), name='admin-product-image-list'),
    path('products/<int:product_id>/', AdminProductDetailAPIView.as_view(), name='admin-product-detail'),
    path('categories/', AdminCategoryListCreateAPIView.as_view(), name='admin-category-list-create'),
    path('categories/<int:category_id>/', AdminCategoryDetailAPIView.as_view(), name='admin-category-detail'),
]
