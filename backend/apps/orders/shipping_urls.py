from django.urls import path

from .shipping_views import CustomerShippingConfigurationAPIView


urlpatterns = [
    path(
        'shipping/',
        CustomerShippingConfigurationAPIView.as_view(),
        name='customer-shipping-configuration',
    ),
]
