from django.urls import path

from .order_views import (
    CustomerOrderCancellationAPIView,
    CustomerOrderDetailAPIView,
    CustomerOrderHistoryAPIView,
    CustomerOrderListCreateAPIView,
)
from .razorpay_views import CustomerRazorpayOrderAPIView, CustomerRazorpayPaymentVerificationAPIView


urlpatterns = [
    path('', CustomerOrderListCreateAPIView.as_view(), name='customer-order-list-create'),
    path('<int:order_id>/razorpay/order/', CustomerRazorpayOrderAPIView.as_view(), name='customer-razorpay-order-create'),
    path('<int:order_id>/razorpay/verify/', CustomerRazorpayPaymentVerificationAPIView.as_view(), name='customer-razorpay-payment-verify'),
    path('<int:order_id>/', CustomerOrderDetailAPIView.as_view(), name='customer-order-detail'),
    path(
        '<int:order_id>/history/',
        CustomerOrderHistoryAPIView.as_view(),
        name='customer-order-history',
    ),
    path(
        '<int:order_id>/cancel/',
        CustomerOrderCancellationAPIView.as_view(),
        name='customer-order-cancel',
    ),
]
