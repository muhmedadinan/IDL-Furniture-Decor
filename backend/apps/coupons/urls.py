from django.urls import path

from .views import AdminCouponDetailAPIView, AdminCouponListCreateAPIView


urlpatterns = [
    path('coupons/', AdminCouponListCreateAPIView.as_view(), name='admin-coupon-list-create'),
    path('coupons/<int:coupon_id>/', AdminCouponDetailAPIView.as_view(), name='admin-coupon-detail'),
]
