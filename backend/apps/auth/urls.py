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
    path('change-email/', EmailChangeRequestAPIView.as_view(), name='change-email'),
    path('verify-email-change/', VerifyEmailChangeOTPAPIView.as_view(), name='verify-email-change'),
]


