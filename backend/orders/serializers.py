from decimal import Decimal

from rest_framework import serializers

from cart.serializers import reject_unknown_fields
from catalog.constants import CUSTOMER_CANCELLATION_REASONS
from .models import CustomerRefundRequest, Order, OrderItem, OrderStatusHistory


class CustomerOrderCheckoutSerializer(serializers.Serializer):
    delivery_address_id = serializers.IntegerField(min_value=1)
    payment_method = serializers.ChoiceField(choices=Order.PaymentMethod.choices)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'delivery_address_id', 'payment_method'})
        return attrs


class CustomerOrderCancellationSerializer(serializers.Serializer):
    reason = serializers.ChoiceField(choices=CUSTOMER_CANCELLATION_REASONS)
    explanation = serializers.CharField(
        required=False,
        allow_blank=True,
        trim_whitespace=True,
    )
    idempotency_key = serializers.UUIDField()

    def validate(self, attrs):
        reject_unknown_fields(
            self.initial_data,
            {'reason', 'explanation', 'idempotency_key'},
        )
        explanation = attrs.get('explanation', '').strip()
        if attrs['reason'] == 'Other' and not explanation:
            raise serializers.ValidationError({
                'explanation': ['Provide an explanation when the reason is Other.'],
            })
        attrs['explanation'] = explanation
        return attrs


class CustomerOrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = (
            'product_name_snapshot',
            'original_unit_price_inclusive',
            'discount_percentage_snapshot',
            'unit_price_inclusive',
            'quantity',
            'line_total_inclusive',
        )


class CustomerOrderSerializer(serializers.ModelSerializer):
    items = CustomerOrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = (
            'id',
            'order_number',
            'customer_name_snapshot',
            'customer_mobile_snapshot',
            'delivery_address_line_1_snapshot',
            'delivery_address_line_2_snapshot',
            'delivery_city_snapshot',
            'delivery_state_snapshot',
            'delivery_postal_code_snapshot',
            'delivery_country_snapshot',
            'status',
            'payment_method',
            'payment_status',
            'currency',
            'items_subtotal_inclusive',
            'shipping_amount_inclusive',
            'payable_total_inclusive',
            'cancellation_reason',
            'created_at',
            'confirmed_at',
            'shipped_at',
            'out_for_delivery_at',
            'delivered_at',
            'cancelled_at',
            'expired_at',
            'items',
        )
        read_only_fields = fields


class CustomerOrderStatusHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderStatusHistory
        fields = (
            'previous_status',
            'new_status',
            'actor_type',
            'reason',
            'created_at',
        )
        read_only_fields = fields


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
