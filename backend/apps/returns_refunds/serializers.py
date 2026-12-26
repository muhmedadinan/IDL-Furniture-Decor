from rest_framework import serializers

from apps.cart.serializers import reject_unknown_fields
from .models import CustomerRefundRequest


class AdminCustomerRefundRequestSerializer(serializers.ModelSerializer):
    order_id = serializers.IntegerField(read_only=True)
    order_number = serializers.UUIDField(source='order.order_number', read_only=True)
    customer_id = serializers.IntegerField(read_only=True)
    decided_by_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = CustomerRefundRequest
        fields = (
            'id', 'order_id', 'order_number', 'customer_id', 'amount', 'currency',
            'status', 'source', 'reason', 'requested_at', 'decided_at',
            'decided_by_id', 'rejection_reason',
        )
        read_only_fields = fields


class AdminCustomerRefundRejectionSerializer(serializers.Serializer):
    rejection_reason = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
        max_length=2000,
    )

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'rejection_reason'})
        reason = attrs['rejection_reason'].strip()
        if not reason:
            raise serializers.ValidationError({
                'rejection_reason': ['A rejection reason is required.'],
            })
        attrs['rejection_reason'] = reason
        return attrs
