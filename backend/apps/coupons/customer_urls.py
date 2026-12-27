from django.urls import path

from .views import CustomerCouponPreviewAPIView


urlpatterns = [
    path('preview/', CustomerCouponPreviewAPIView.as_view(), name='customer-coupon-preview'),
]
