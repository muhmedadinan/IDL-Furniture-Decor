from decimal import Decimal

from rest_framework import serializers

from apps.cart.serializers import reject_unknown_fields
from apps.orders.models import Order


class CheckoutCartSnapshotItemSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1)


class CustomerOrderCheckoutSerializer(serializers.Serializer):
    delivery_address_id = serializers.IntegerField(min_value=1)
    payment_method = serializers.ChoiceField(choices=Order.PaymentMethod.choices)
    coupon_code = serializers.CharField(required=False, allow_blank=True, max_length=64, trim_whitespace=True)
    wallet_amount_inclusive = serializers.DecimalField(
        required=False,
        max_digits=16,
        decimal_places=2,
        min_value=Decimal('0.00'),
    )
    idempotency_key = serializers.UUIDField(required=False)
    cart_snapshot = CheckoutCartSnapshotItemSerializer(many=True, required=False)
    buy_now_item = CheckoutCartSnapshotItemSerializer(required=False)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {
            'delivery_address_id',
            'payment_method',
            'coupon_code',
            'wallet_amount_inclusive',
            'idempotency_key',
            'cart_snapshot',
            'buy_now_item',
        })
        wallet_amount = attrs.get('wallet_amount_inclusive', Decimal('0.00'))
        has_buy_now = 'buy_now_item' in attrs
        if has_buy_now and 'cart_snapshot' in attrs:
            raise serializers.ValidationError({
                'buy_now_item': ['Buy Now checkout cannot be combined with a cart snapshot.'],
            })
        requires_idempotency = (
            attrs['payment_method'] in {Order.PaymentMethod.RAZORPAY, Order.PaymentMethod.WALLET}
            or wallet_amount > 0
        )
        if requires_idempotency and 'idempotency_key' not in attrs:
            raise serializers.ValidationError({
                'idempotency_key': ['This field is required for idempotent checkout.'],
            })
        if attrs['payment_method'] == Order.PaymentMethod.COD and wallet_amount > 0 and not has_buy_now:
            if 'cart_snapshot' not in attrs or not attrs['cart_snapshot']:
                raise serializers.ValidationError({
                    'cart_snapshot': ['A non-empty cart snapshot is required for COD with Wallet.'],
                })
            product_ids = [item['product_id'] for item in attrs['cart_snapshot']]
            if len(product_ids) != len(set(product_ids)):
                raise serializers.ValidationError({
                    'cart_snapshot': ['Each product must appear only once in the cart snapshot.'],
                })
        elif 'cart_snapshot' in attrs:
            raise serializers.ValidationError({
                'cart_snapshot': ['Cart snapshots are only accepted for COD with a Wallet contribution.'],
            })
        attrs['wallet_amount_inclusive'] = wallet_amount
        attrs['coupon_code'] = attrs.get('coupon_code', '').strip()
        return attrs


class CheckoutIntentSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    status = serializers.CharField()
    payment_method = serializers.CharField()
    items_subtotal_inclusive = serializers.DecimalField(max_digits=16, decimal_places=2)
    coupon_code_snapshot = serializers.CharField()
    coupon_discount_inclusive = serializers.DecimalField(max_digits=16, decimal_places=2)
    shipping_amount_inclusive = serializers.DecimalField(max_digits=16, decimal_places=2)
    wallet_amount_inclusive = serializers.DecimalField(max_digits=16, decimal_places=2)
    razorpay_amount_inclusive = serializers.DecimalField(max_digits=16, decimal_places=2)
    currency = serializers.CharField()
