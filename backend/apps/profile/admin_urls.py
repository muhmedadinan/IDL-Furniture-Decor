from django.urls import path

from .views import (
    AdminCustomerBlockAPIView,
    AdminCustomerDetailAPIView,
    AdminCustomerListAPIView,
    AdminCustomerUnblockAPIView,
)


urlpatterns = [
    path('customers/', AdminCustomerListAPIView.as_view(), name='admin-customer-list'),
    path(
        'customers/<int:customer_id>/',
        AdminCustomerDetailAPIView.as_view(),
        name='admin-customer-detail',
    ),
    path(
        'customers/<int:customer_id>/block/',
        AdminCustomerBlockAPIView.as_view(),
        name='admin-customer-block',
    ),
    path(
        'customers/<int:customer_id>/unblock/',
        AdminCustomerUnblockAPIView.as_view(),
        name='admin-customer-unblock',
    ),
]
