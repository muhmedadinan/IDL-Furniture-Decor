from rest_framework import serializers

from .cart_serializers import reject_unknown_fields


class RazorpayPaymentVerificationSerializer(serializers.Serializer):
    razorpay_order_id = serializers.CharField(max_length=128, trim_whitespace=True)
    razorpay_payment_id = serializers.CharField(max_length=128, trim_whitespace=True)
    razorpay_signature = serializers.RegexField(r'^[0-9a-fA-F]{64}$', max_length=64)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {
            'razorpay_order_id', 'razorpay_payment_id', 'razorpay_signature',
        })
        return attrs
