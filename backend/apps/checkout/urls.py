from django.urls import path

from apps.checkout.views import (
    CustomerCheckoutAttemptStatusAPIView,
    CustomerCheckoutIntentCancelAPIView,
    CustomerOrderListCreateAPIView,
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
]
