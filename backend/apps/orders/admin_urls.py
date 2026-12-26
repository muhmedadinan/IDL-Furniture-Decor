from django.urls import path

from .shipping_views import AdminCommerceConfigurationAPIView
from .admin_views import (
    AdminOrderDetailAPIView,
    AdminOrderListAPIView,
    AdminOrderStatusTransitionAPIView,
)


urlpatterns = [
    path(
        'settings/shipping/',
        AdminCommerceConfigurationAPIView.as_view(),
        name='admin-shipping-configuration',
    ),
    path('orders/', AdminOrderListAPIView.as_view(), name='admin-order-list'),
    path('orders/<int:order_id>/', AdminOrderDetailAPIView.as_view(), name='admin-order-detail'),
    path(
        'orders/<int:order_id>/status/',
        AdminOrderStatusTransitionAPIView.as_view(),
        name='admin-order-status-transition',
    ),
]
