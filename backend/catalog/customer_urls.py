from django.urls import path

from .views import CustomerProductListAPIView


urlpatterns = [
    path('', CustomerProductListAPIView.as_view(), name='customer-product-list'),
]
