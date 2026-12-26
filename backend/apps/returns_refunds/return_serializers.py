from rest_framework import serializers

from apps.cart.serializers import reject_unknown_fields
from .models import RETURN_REASON_CHOICES, ReturnRequest, ReturnRequestItem


def _reject_unknown_item_fields(initial_data, allowed_fields):
    raw_items = initial_data.get('items') if hasattr(initial_data, 'get') else None
    if not isinstance(raw_items, list):
        return
    item_errors = {}
    for index, raw_item in enumerate(raw_items):
        if not hasattr(raw_item, 'keys'):
            item_errors[index] = {'non_field_errors': ['Expected an object for each item.']}
            continue
        try:
            reject_unknown_fields(raw_item, allowed_fields)
        except serializers.ValidationError as exc:
            item_errors[index] = exc.detail
    if item_errors:
        raise serializers.ValidationError({'items': item_errors})


class ReturnRequestItemInputSerializer(serializers.Serializer):
    order_item_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1)
    reason = serializers.ChoiceField(choices=RETURN_REASON_CHOICES)
    explanation = serializers.CharField(
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        max_length=2000,
    )

    def validate(self, attrs):
        explanation = (attrs.get('explanation') or '').strip()
        if attrs['reason'] == 'Other' and not explanation:
            raise serializers.ValidationError({
                'explanation': ['Provide an explanation when selecting Other.'],
            })
        attrs['explanation'] = explanation
        return attrs


class CustomerReturnRequestCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.UUIDField()
    items = ReturnRequestItemInputSerializer(many=True, allow_empty=False)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'idempotency_key', 'items'})
        _reject_unknown_item_fields(
            self.initial_data,
            {'order_item_id', 'quantity', 'reason', 'explanation'},
        )
        return attrs


class ReturnRequestItemSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(source='order_item.product_id', read_only=True)
    product_name = serializers.CharField(source='order_item.product_name_snapshot', read_only=True)
    purchased_quantity = serializers.IntegerField(source='order_item.quantity', read_only=True)
    unit_price_inclusive = serializers.DecimalField(
        source='order_item.unit_price_inclusive',
        max_digits=12,
        decimal_places=2,
        read_only=True,
    )

    class Meta:
        model = ReturnRequestItem
        fields = (
            'id',
            'order_item_id',
            'product_id',
            'product_name',
            'purchased_quantity',
            'unit_price_inclusive',
            'requested_quantity',
            'reason',
            'explanation',
            'accepted_quantity',
            'rejected_quantity',
            'saleable_quantity',
            'is_saleable',
            'company_fault',
            'inventory_restored',
            'refund_amount',
        )
        read_only_fields = fields


class ReturnRequestSerializer(serializers.ModelSerializer):
    order_id = serializers.IntegerField(read_only=True)
    order_number = serializers.UUIDField(source='order.order_number', read_only=True)
    customer_id = serializers.IntegerField(read_only=True)
    customer_name = serializers.CharField(source='order.customer_name_snapshot', read_only=True)
    payment_method = serializers.CharField(source='order.payment_method', read_only=True)
    payment_status = serializers.CharField(source='order.payment_status', read_only=True)
    shipping_amount_inclusive = serializers.DecimalField(
        source='order.shipping_amount_inclusive',
        max_digits=16,
        decimal_places=2,
        read_only=True,
    )
    decided_by_id = serializers.IntegerField(read_only=True)
    items = ReturnRequestItemSerializer(many=True, read_only=True)

    class Meta:
        model = ReturnRequest
        fields = (
            'id',
            'order_id',
            'order_number',
            'customer_id',
            'customer_name',
            'payment_method',
            'payment_status',
            'shipping_amount_inclusive',
            'status',
            'currency',
            'product_refund_amount',
            'shipping_refund_amount',
            'refund_amount',
            'wallet_credited',
            'wallet_transaction_id',
            'inspection_notes',
            'requested_at',
            'decided_at',
            'decided_by_id',
            'rejection_reason',
            'items',
        )
        read_only_fields = fields


class AdminReturnItemDecisionSerializer(serializers.Serializer):
    item_id = serializers.IntegerField(min_value=1)
    accepted_quantity = serializers.IntegerField(min_value=0)
    rejected_quantity = serializers.IntegerField(min_value=0)
    saleable_quantity = serializers.IntegerField(min_value=0, required=False, allow_null=True, default=None)
    is_saleable = serializers.BooleanField(required=False, allow_null=True, default=None)
    company_fault = serializers.BooleanField(required=False, allow_null=True, default=None)

    def validate(self, attrs):
        saleable_qty = attrs.get('saleable_quantity')
        is_saleable = attrs.get('is_saleable')
        if saleable_qty is not None and is_saleable is not None:
            if is_saleable and saleable_qty == 0:
                raise serializers.ValidationError({
                    'saleable_quantity': ['saleable_quantity cannot be 0 when is_saleable is true.'],
                })
            if not is_saleable and saleable_qty > 0:
                raise serializers.ValidationError({
                    'is_saleable': ['is_saleable cannot be false when saleable_quantity is greater than 0.'],
                })
        return attrs


class AdminApproveReturnRequestSerializer(serializers.Serializer):
    items = AdminReturnItemDecisionSerializer(many=True, allow_empty=False)
    inspection_notes = serializers.CharField(
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        max_length=2000,
    )

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'items', 'inspection_notes'})
        _reject_unknown_item_fields(
            self.initial_data,
            {
                'item_id', 'accepted_quantity', 'rejected_quantity',
                'saleable_quantity', 'is_saleable', 'company_fault',
            },
        )
        return attrs


class AdminRejectReturnRequestSerializer(serializers.Serializer):
    rejection_reason = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
        max_length=2000,
    )
    inspection_notes = serializers.CharField(
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        max_length=2000,
    )

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'rejection_reason', 'inspection_notes'})
        reason = attrs['rejection_reason'].strip()
        if not reason:
            raise serializers.ValidationError({
                'rejection_reason': ['A rejection reason is required.'],
            })
        attrs['rejection_reason'] = reason
        return attrs
