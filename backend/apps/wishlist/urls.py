from django.urls import path

from .views import (
    CustomerWishlistAPIView,
    CustomerWishlistItemCreateAPIView,
    CustomerWishlistItemDetailAPIView,
)


urlpatterns = [
    path('', CustomerWishlistAPIView.as_view(), name='customer-wishlist'),
    path('items/', CustomerWishlistItemCreateAPIView.as_view(), name='customer-wishlist-items'),
    path(
        'items/<int:item_id>/',
        CustomerWishlistItemDetailAPIView.as_view(),
        name='customer-wishlist-item-detail',
    ),
]
