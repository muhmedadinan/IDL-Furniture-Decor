from django.urls import path

from .views import CustomerProfileAPIView, ProfileImageUploadAPIView


urlpatterns = [
    path('profile/', CustomerProfileAPIView.as_view(), name='customer-profile'),
    path(
        'profile/image/',
        ProfileImageUploadAPIView.as_view(),
        name='profile-image-upload',
    ),
]
