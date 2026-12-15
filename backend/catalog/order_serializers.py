from decimal import Decimal

from rest_framework import serializers

from .cart_serializers import reject_unknown_fields
from .constants import CUSTOMER_CANCELLATION_REASONS
from .models import CommerceConfiguration, Order, OrderItem, OrderStatusHistory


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


class AdminCommerceConfigurationSerializer(serializers.ModelSerializer):
    shipping_amount_inclusive = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal('0.00'),
    )

    class Meta:
        model = CommerceConfiguration
        fields = ('shipping_amount_inclusive', 'updated_at')
        read_only_fields = ('updated_at',)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'shipping_amount_inclusive'})
        if not attrs:
            raise serializers.ValidationError({
                'shipping_amount_inclusive': ['Provide a shipping amount to update.'],
            })
        return attrs
