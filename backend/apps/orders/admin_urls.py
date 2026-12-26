from django.urls import path

from .admin_views import (
    AdminOrderDetailAPIView,
    AdminOrderListAPIView,
    AdminOrderStatusTransitionAPIView,
)


urlpatterns = [
    path('orders/', AdminOrderListAPIView.as_view(), name='admin-order-list'),
    path('orders/<int:order_id>/', AdminOrderDetailAPIView.as_view(), name='admin-order-detail'),
    path(
        'orders/<int:order_id>/status/',
        AdminOrderStatusTransitionAPIView.as_view(),
        name='admin-order-status-transition',
    ),
]
