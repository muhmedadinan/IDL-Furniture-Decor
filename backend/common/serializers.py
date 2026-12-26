from rest_framework import serializers


def reject_unknown_fields(data, allowed_fields):
    if hasattr(data, 'keys'):
        unknown_fields = set(data.keys()) - allowed_fields
        if unknown_fields:
            raise serializers.ValidationError({
                field: ['Unknown or unsupported field.']
                for field in sorted(unknown_fields)
            })
