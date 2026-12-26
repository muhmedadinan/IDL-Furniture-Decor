from decimal import Decimal

from rest_framework import serializers

from apps.cart.serializers import reject_unknown_fields

from .models import Coupon


class CustomerCouponPreviewItemSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1)


class CustomerCouponPreviewSerializer(serializers.Serializer):
    coupon_code = serializers.CharField(
        required=True,
        allow_blank=False,
        max_length=64,
        trim_whitespace=True,
        error_messages={
            'required': 'Enter a coupon code.',
            'blank': 'Enter a coupon code.',
        },
    )
    buy_now_item = CustomerCouponPreviewItemSerializer(required=False)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'coupon_code', 'buy_now_item'})
        return attrs


class AdminCouponSerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()

    class Meta:
        model = Coupon
        fields = (
            'id', 'code', 'discount_type', 'discount_value', 'is_active',
            'valid_from', 'valid_until', 'status', 'created_at', 'updated_at',
        )
        read_only_fields = ('id', 'status', 'created_at', 'updated_at')

    def get_status(self, obj):
        from django.utils import timezone

        now = timezone.now()
        if not obj.is_active:
            return 'inactive'
        if obj.valid_from and obj.valid_from > now:
            return 'scheduled'
        if obj.valid_until and obj.valid_until <= now:
            return 'expired'
        return 'active'

    def validate_code(self, value):
        value = value.strip().upper()
        if not value:
            raise serializers.ValidationError('Coupon code is required.')
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        discount_type = attrs.get('discount_type', getattr(self.instance, 'discount_type', None))
        discount_value = attrs.get('discount_value', getattr(self.instance, 'discount_value', None))
        expected = {
            Coupon.DiscountType.FIXED: Decimal('300.00'),
            Coupon.DiscountType.PERCENTAGE: Decimal('10.00'),
        }
        if discount_type in expected and discount_value is not None and discount_value != expected[discount_type]:
            raise serializers.ValidationError({
                'discount_value': 'Existing coupon rules allow only ₹300 fixed or 10% discounts.',
            })
        valid_from = attrs.get('valid_from', getattr(self.instance, 'valid_from', None))
        valid_until = attrs.get('valid_until', getattr(self.instance, 'valid_until', None))
        if valid_from and valid_until and valid_until <= valid_from:
            raise serializers.ValidationError({'valid_until': 'Expiry must be later than the start time.'})
        return attrs
