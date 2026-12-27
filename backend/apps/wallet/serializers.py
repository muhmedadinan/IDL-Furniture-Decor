from rest_framework import serializers

from .models import WalletTransaction


class CustomerWalletSummarySerializer(serializers.Serializer):
    balance = serializers.DecimalField(max_digits=16, decimal_places=2)
    available_balance = serializers.DecimalField(max_digits=16, decimal_places=2)
    currency = serializers.CharField()


CUSTOMER_REASON_LABELS = {
    WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND: 'Refund: item unavailable after payment',
    WalletTransaction.Reason.EXPIRED_INTENT_LATE_CAPTURE: 'Refund: payment completed after checkout was cancelled',
    WalletTransaction.Reason.ADDITIONAL_CAPTURE_AUTO_REFUND: 'Refund: additional payment capture',
    WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND: 'Refund: eligible order cancellation',
    WalletTransaction.Reason.ADMIN_APPROVED_REFUND: 'Refund: approved cancellation or return',
    WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT: 'Wallet used for checkout',
}


class CustomerWalletTransactionSerializer(serializers.ModelSerializer):
    reason_label = serializers.SerializerMethodField()

    class Meta:
        model = WalletTransaction
        fields = (
            'id',
            'entry_type',
            'amount',
            'currency',
            'reason',
            'reason_label',
            'balance_after',
            'created_at',
        )
        read_only_fields = fields

    def get_reason_label(self, transaction):
        return CUSTOMER_REASON_LABELS.get(transaction.reason, 'Wallet transaction')
