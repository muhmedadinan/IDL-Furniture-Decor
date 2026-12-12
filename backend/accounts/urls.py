from django.urls import path
from .views import (
    RegisterAPIView, 
    VerifyOTPAPIView, 
    ResendOTPAPIView, 
    CustomerLoginAPIView,
    ForgotPasswordAPIView,
    VerifyResetOTPAPIView,
    ResetPasswordAPIView,
    ChangePasswordAPIView,
    CustomerProfileAPIView,
    ProfileImageUploadAPIView,
    CustomerAddressListCreateAPIView,
    CustomerAddressDetailAPIView,
    SetDefaultAddressAPIView,
    EmailChangeRequestAPIView,
    VerifyEmailChangeOTPAPIView,
    GoogleAuthenticationAPIView,
    GoogleAccountLinkAPIView,
)


urlpatterns = [
    path('register/', RegisterAPIView.as_view(), name='register'),
    path('verify-otp/', VerifyOTPAPIView.as_view(), name='verify-otp'),
    path('resend-otp/', ResendOTPAPIView.as_view(), name='resend-otp'),
    path('login/', CustomerLoginAPIView.as_view(), name='customer-login'),
    path('google-auth/', GoogleAuthenticationAPIView.as_view(), name='google-auth'),
    path('google-link/', GoogleAccountLinkAPIView.as_view(), name='google-link'),
    path('forgot-password/', ForgotPasswordAPIView.as_view(), name='forgot-password'),
    path('verify-reset-otp/', VerifyResetOTPAPIView.as_view(), name='verify-reset-otp'),
    path('reset-password/', ResetPasswordAPIView.as_view(), name='reset-password'),
    path('change-password/', ChangePasswordAPIView.as_view(), name='change-password'),
    path('profile/', CustomerProfileAPIView.as_view(), name='customer-profile'),
    path('profile/image/', ProfileImageUploadAPIView.as_view(), name='profile-image-upload'),
    path('addresses/', CustomerAddressListCreateAPIView.as_view(), name='customer-addresses'),
    path('addresses/<int:address_id>/', CustomerAddressDetailAPIView.as_view(), name='customer-address-detail'),
    path('addresses/<int:address_id>/set-default/', SetDefaultAddressAPIView.as_view(), name='set-default-address'),
    path('change-email/', EmailChangeRequestAPIView.as_view(), name='change-email'),
    path('verify-email-change/', VerifyEmailChangeOTPAPIView.as_view(), name='verify-email-change'),
]


