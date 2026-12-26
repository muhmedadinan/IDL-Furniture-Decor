from django.urls import path

from apps.checkout.views import (
    CustomerCheckoutAttemptStatusAPIView,
    CustomerCheckoutIntentCancelAPIView,
    CustomerOrderListCreateAPIView,
)
from apps.payments.razorpay_views import (
    CustomerRazorpayIntentOrderAPIView,
    CustomerRazorpayIntentVerificationAPIView,
)


urlpatterns = [
    path('', CustomerOrderListCreateAPIView.as_view(), name='customer-order-list-create'),
    path(
        'checkout-attempts/<uuid:idempotency_key>/',
        CustomerCheckoutAttemptStatusAPIView.as_view(),
        name='customer-checkout-attempt-status',
    ),
    path(
        'checkout-intents/<int:intent_id>/cancel/',
        CustomerCheckoutIntentCancelAPIView.as_view(),
        name='customer-checkout-intent-cancel',
    ),
    path(
        'checkout-intents/<int:intent_id>/razorpay/order/',
        CustomerRazorpayIntentOrderAPIView.as_view(),
        name='customer-razorpay-intent-order-create',
    ),
    path(
        'checkout-intents/<int:intent_id>/razorpay/verify/',
        CustomerRazorpayIntentVerificationAPIView.as_view(),
        name='customer-razorpay-intent-payment-verify',
    ),
]
