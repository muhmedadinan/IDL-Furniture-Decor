from django.urls import path

from apps.payments.razorpay_views import (
    CustomerRazorpayIntentOrderAPIView,
    CustomerRazorpayIntentVerificationAPIView,
    CustomerRazorpayOrderAPIView,
    CustomerRazorpayPaymentVerificationAPIView,
)


urlpatterns = [
    path(
        '<int:order_id>/razorpay/order/',
        CustomerRazorpayOrderAPIView.as_view(),
        name='customer-razorpay-order-create',
    ),
    path(
        '<int:order_id>/razorpay/verify/',
        CustomerRazorpayPaymentVerificationAPIView.as_view(),
        name='customer-razorpay-payment-verify',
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
