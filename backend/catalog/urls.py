from django.urls import path

from .views import (
    AdminCategoryDetailAPIView,
    AdminCategoryListCreateAPIView,
    AdminProductDetailAPIView,
    AdminProductImageDetailAPIView,
    AdminProductImageListAPIView,
    AdminProductListAPIView,
)
from .commerce_views import AdminCommerceConfigurationAPIView
from orders.views import (
    AdminApproveCustomerRefundRequestAPIView,
    AdminCustomerRefundRequestListAPIView,
    AdminRejectCustomerRefundRequestAPIView,
)
from payments.admin_views import AdminPaymentOrderDetailAPIView, AdminPaymentOrderListAPIView
from payments.razorpay_views import (
    AdminRazorpayRefundAPIView,
    AdminRazorpayRefundReconciliationAPIView,
)


urlpatterns = [
    path('settings/shipping/', AdminCommerceConfigurationAPIView.as_view(), name='admin-shipping-configuration'),
    path('refund-requests/', AdminCustomerRefundRequestListAPIView.as_view(), name='admin-customer-refund-request-list'),
    path('refund-requests/<int:request_id>/approve/', AdminApproveCustomerRefundRequestAPIView.as_view(), name='admin-customer-refund-request-approve'),
    path('refund-requests/<int:request_id>/reject/', AdminRejectCustomerRefundRequestAPIView.as_view(), name='admin-customer-refund-request-reject'),
    path('payments/razorpay/refunds/<int:refund_id>/submit/', AdminRazorpayRefundAPIView.as_view(), name='admin-razorpay-refund-submit'),
    path('payments/razorpay/refunds/<int:refund_id>/reconcile/', AdminRazorpayRefundReconciliationAPIView.as_view(), name='admin-razorpay-refund-reconcile'),
    path('payments/', AdminPaymentOrderListAPIView.as_view(), name='admin-payment-list'),
    path('payments/<int:order_id>/', AdminPaymentOrderDetailAPIView.as_view(), name='admin-payment-detail'),
    path('products/', AdminProductListAPIView.as_view(), name='admin-product-list'),
    path('products/<int:product_id>/images/<int:image_id>/', AdminProductImageDetailAPIView.as_view(), name='admin-product-image-detail'),
    path('products/<int:product_id>/images/', AdminProductImageListAPIView.as_view(), name='admin-product-image-list'),
    path('products/<int:product_id>/', AdminProductDetailAPIView.as_view(), name='admin-product-detail'),
    path('categories/', AdminCategoryListCreateAPIView.as_view(), name='admin-category-list-create'),
    path('categories/<int:category_id>/', AdminCategoryDetailAPIView.as_view(), name='admin-category-detail'),
]
