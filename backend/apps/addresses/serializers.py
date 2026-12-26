from rest_framework import serializers

from common.indian_states import get_canonical_state_name

from .models import Address


class AddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = Address
        fields = [
            'id',
            'full_name',
            'phone_number',
            'address_type',
            'address_line_1',
            'address_line_2',
            'city',
            'state',
            'postal_code',
            'country',
            'is_default',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'is_default', 'created_at', 'updated_at']

    def validate_state(self, value):
        canonical = get_canonical_state_name(value)
        if canonical is None:
            raise serializers.ValidationError('Select a valid Indian state or union territory.')
        return canonical
