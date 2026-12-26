from decimal import Decimal

from rest_framework import serializers

from apps.cart.serializers import reject_unknown_fields
from .models import CommerceConfiguration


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
