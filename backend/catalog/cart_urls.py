from django.urls import path

from .cart_views import (
    CustomerCartAPIView,
    CustomerCartItemCreateAPIView,
    CustomerCartItemDetailAPIView,
)


urlpatterns = [
    path('', CustomerCartAPIView.as_view(), name='customer-cart'),
    path('items/', CustomerCartItemCreateAPIView.as_view(), name='customer-cart-items'),
    path(
        'items/<int:item_id>/',
        CustomerCartItemDetailAPIView.as_view(),
        name='customer-cart-item-detail',
    ),
]
