from django.urls import path

from .views import CustomerOrderInvoiceAPIView, CustomerOrderInvoicePDFAPIView


urlpatterns = [
    path('<int:order_id>/invoice/', CustomerOrderInvoiceAPIView.as_view(), name='customer-order-invoice'),
    path('<int:order_id>/invoice/pdf/', CustomerOrderInvoicePDFAPIView.as_view(), name='customer-order-invoice-pdf'),
]
