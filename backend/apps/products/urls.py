from django.urls import path

from .views import (
    AdminProductDetailAPIView,
    AdminProductImageDetailAPIView,
    AdminProductImageListAPIView,
    AdminProductListAPIView,
)
from .commerce_views import AdminCommerceConfigurationAPIView
from apps.payments.admin_views import (
    AdminCODCollectionAPIView,
    AdminPaymentOrderDetailAPIView,
    AdminPaymentOrderListAPIView,
)
from apps.payments.razorpay_views import (
    AdminRazorpayRefundAPIView,
    AdminRazorpayRefundReconciliationAPIView,
)


urlpatterns = [
    path('settings/shipping/', AdminCommerceConfigurationAPIView.as_view(), name='admin-shipping-configuration'),
    path('payments/razorpay/refunds/<int:refund_id>/submit/', AdminRazorpayRefundAPIView.as_view(), name='admin-razorpay-refund-submit'),
    path('payments/razorpay/refunds/<int:refund_id>/reconcile/', AdminRazorpayRefundReconciliationAPIView.as_view(), name='admin-razorpay-refund-reconcile'),
    path('payments/', AdminPaymentOrderListAPIView.as_view(), name='admin-payment-list'),
    path('payments/<int:order_id>/cod-collect/', AdminCODCollectionAPIView.as_view(), name='admin-payment-cod-collect'),
    path('payments/<int:order_id>/', AdminPaymentOrderDetailAPIView.as_view(), name='admin-payment-detail'),
    path('products/', AdminProductListAPIView.as_view(), name='admin-product-list'),
    path('products/<int:product_id>/images/<int:image_id>/', AdminProductImageDetailAPIView.as_view(), name='admin-product-image-detail'),
    path('products/<int:product_id>/images/', AdminProductImageListAPIView.as_view(), name='admin-product-image-list'),
    path('products/<int:product_id>/', AdminProductDetailAPIView.as_view(), name='admin-product-detail'),
]
