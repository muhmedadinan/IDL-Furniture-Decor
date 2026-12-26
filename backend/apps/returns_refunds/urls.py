from django.urls import path

from .views import (
    AdminApproveCustomerRefundRequestAPIView,
    AdminCustomerRefundRequestListAPIView,
    AdminRefundListAPIView,
    AdminRejectCustomerRefundRequestAPIView,
)
from .return_views import (
    AdminApproveReturnRequestAPIView,
    AdminRejectReturnRequestAPIView,
    AdminReturnRequestListAPIView,
)


urlpatterns = [
    path('refunds/', AdminRefundListAPIView.as_view(), name='admin-refund-list'),
    path('refund-requests/', AdminCustomerRefundRequestListAPIView.as_view(), name='admin-customer-refund-request-list'),
    path('refund-requests/<int:request_id>/approve/', AdminApproveCustomerRefundRequestAPIView.as_view(), name='admin-customer-refund-request-approve'),
    path('refund-requests/<int:request_id>/reject/', AdminRejectCustomerRefundRequestAPIView.as_view(), name='admin-customer-refund-request-reject'),
    path('returns/', AdminReturnRequestListAPIView.as_view(), name='admin-return-request-list'),
    path('returns/<int:return_id>/approve/', AdminApproveReturnRequestAPIView.as_view(), name='admin-return-request-approve'),
    path('returns/<int:return_id>/reject/', AdminRejectReturnRequestAPIView.as_view(), name='admin-return-request-reject'),
]
