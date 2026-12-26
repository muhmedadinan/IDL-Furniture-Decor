from django.urls import path

from apps.orders.views import (
    CustomerOrderCancellationAPIView,
    CustomerOrderDetailAPIView,
    CustomerOrderHistoryAPIView,
)


urlpatterns = [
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
