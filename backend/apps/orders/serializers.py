from decimal import Decimal, ROUND_HALF_EVEN

from rest_framework import serializers

from apps.cart.serializers import reject_unknown_fields
from apps.products.constants import CUSTOMER_CANCELLATION_REASONS
from .models import Order, OrderItem, OrderStatusHistory


CENT = Decimal('0.01')


def _format_money(value):
    return format(value.quantize(CENT, rounding=ROUND_HALF_EVEN), '.2f')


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
    product_image = serializers.SerializerMethodField()

    def get_product_image(self, obj):
        product = getattr(obj, 'product', None)
        if product is None:
            return ''
        images = list(product.images.all())
        image = next((item for item in images if item.is_primary), images[0] if images else None)
        if not image or not image.image:
            return ''
        try:
            url = image.image.url
        except ValueError:
            return ''
        request = self.context.get('request')
        return request.build_absolute_uri(url) if request else url

    class Meta:
        model = OrderItem
        fields = (
            'id',
            'product_id',
            'product_name_snapshot',
            'product_image',
            'original_unit_price_inclusive',
            'discount_percentage_snapshot',
            'unit_price_inclusive',
            'quantity',
            'line_total_inclusive',
        )


class CustomerOrderSerializer(serializers.ModelSerializer):
    items = CustomerOrderItemSerializer(many=True, read_only=True)
    original_items_subtotal_inclusive = serializers.SerializerMethodField()
    product_discount_inclusive = serializers.SerializerMethodField()
    final_order_amount_inclusive = serializers.SerializerMethodField()
    return_summary = serializers.SerializerMethodField()

    def get_return_summary(self, obj):
        from apps.returns_refunds.return_services import get_order_return_eligibility

        existing = getattr(obj, 'return_request', None)
        eligibility = get_order_return_eligibility(obj, existing_request=existing)
        return {
            'eligible': eligibility['eligible'],
            'ineligibility_reason': eligibility['reason'],
            'deadline_at': eligibility['deadline_at'],
            'request': (
                {
                    'id': existing.pk,
                    'status': existing.status,
                    'refund_amount': _format_money(existing.refund_amount),
                    'wallet_credited': existing.wallet_credited,
                    'requested_at': existing.requested_at.isoformat() if existing.requested_at else None,
                    'rejection_reason': existing.rejection_reason,
                }
                if existing is not None
                else None
            ),
        }

    def get_original_items_subtotal_inclusive(self, obj):
        total = sum(
            (item.original_unit_price_inclusive * item.quantity for item in obj.items.all()),
            Decimal('0.00'),
        )
        return _format_money(total)

    def get_product_discount_inclusive(self, obj):
        original = sum(
            (item.original_unit_price_inclusive * item.quantity for item in obj.items.all()),
            Decimal('0.00'),
        )
        discount = max(original - obj.items_subtotal_inclusive, Decimal('0.00'))
        return _format_money(discount)

    def get_final_order_amount_inclusive(self, obj):
        final_amount = (
            obj.items_subtotal_inclusive
            + obj.shipping_amount_inclusive
            - obj.coupon_discount_inclusive
        )
        return _format_money(max(final_amount, Decimal('0.00')))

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
            'original_items_subtotal_inclusive',
            'product_discount_inclusive',
            'items_subtotal_inclusive',
            'coupon_code_snapshot',
            'coupon_discount_inclusive',
            'shipping_amount_inclusive',
            'final_order_amount_inclusive',
            'wallet_amount_inclusive',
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
            'return_summary',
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
