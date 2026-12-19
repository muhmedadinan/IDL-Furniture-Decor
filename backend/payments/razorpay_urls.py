from django.urls import path

from payments.razorpay_views import CustomerRazorpayOrderAPIView, CustomerRazorpayPaymentVerificationAPIView


urlpatterns = [
    path('<int:order_id>/razorpay/order/', CustomerRazorpayOrderAPIView.as_view(), name='customer-razorpay-order-create'),
    path('<int:order_id>/razorpay/verify/', CustomerRazorpayPaymentVerificationAPIView.as_view(), name='customer-razorpay-payment-verify'),
]
