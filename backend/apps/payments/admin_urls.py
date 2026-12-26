from django.urls import path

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
    path(
        'payments/razorpay/refunds/<int:refund_id>/submit/',
        AdminRazorpayRefundAPIView.as_view(),
        name='admin-razorpay-refund-submit',
    ),
    path(
        'payments/razorpay/refunds/<int:refund_id>/reconcile/',
        AdminRazorpayRefundReconciliationAPIView.as_view(),
        name='admin-razorpay-refund-reconcile',
    ),
    path(
        'payments/',
        AdminPaymentOrderListAPIView.as_view(),
        name='admin-payment-list',
    ),
    path(
        'payments/<int:order_id>/cod-collect/',
        AdminCODCollectionAPIView.as_view(),
        name='admin-payment-cod-collect',
    ),
    path(
        'payments/<int:order_id>/',
        AdminPaymentOrderDetailAPIView.as_view(),
        name='admin-payment-detail',
    ),
]
