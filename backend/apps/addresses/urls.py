from django.urls import path

from .views import (
    CustomerAddressDetailAPIView,
    CustomerAddressListCreateAPIView,
    SetDefaultAddressAPIView,
)


urlpatterns = [
    path('addresses/', CustomerAddressListCreateAPIView.as_view(), name='customer-addresses'),
    path('addresses/<int:address_id>/', CustomerAddressDetailAPIView.as_view(), name='customer-address-detail'),
    path('addresses/<int:address_id>/set-default/', SetDefaultAddressAPIView.as_view(), name='set-default-address'),
]
