from django.urls import path

from .views import AdminStoreConfigurationAPIView


urlpatterns = [
    path('settings/store/', AdminStoreConfigurationAPIView.as_view(), name='admin-store-configuration'),
]
