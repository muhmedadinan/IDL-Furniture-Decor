from django.urls import path

from apps.wallet.views import CustomerWalletSummaryAPIView, CustomerWalletTransactionListAPIView


urlpatterns = [
    path('', CustomerWalletSummaryAPIView.as_view(), name='customer-wallet-summary'),
    path('transactions/', CustomerWalletTransactionListAPIView.as_view(), name='customer-wallet-transactions'),
]
