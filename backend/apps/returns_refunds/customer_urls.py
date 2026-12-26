from django.urls import path

from .return_views import CustomerOrderReturnAPIView


urlpatterns = [
    path('<int:order_id>/returns/', CustomerOrderReturnAPIView.as_view(), name='customer-order-returns'),
]
