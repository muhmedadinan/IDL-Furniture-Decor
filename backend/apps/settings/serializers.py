import os
import warnings

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from PIL import Image, UnidentifiedImageError
from rest_framework import serializers

from common.indian_states import get_canonical_state_name, get_gst_state_code

from .models import GSTIN_REGEX, INVOICE_PREFIX_REGEX, StoreConfiguration


MAX_LOGO_SIZE = 2 * 1024 * 1024
ALLOWED_LOGO_FORMATS = {'JPEG': {'.jpg', '.jpeg'}, 'PNG': {'.png'}, 'WEBP': {'.webp'}}


def _validate_store_logo(uploaded_file):
    if uploaded_file.size > MAX_LOGO_SIZE:
        raise serializers.ValidationError('Store logo size cannot exceed 2 MB.')
    try:
        uploaded_file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(uploaded_file) as image:
                image_format = image.format
                if image_format not in ALLOWED_LOGO_FORMATS:
                    raise serializers.ValidationError('Only JPG, PNG, and WEBP logos are allowed.')
                extension = os.path.splitext(uploaded_file.name)[1].lower()
                if extension not in ALLOWED_LOGO_FORMATS[image_format]:
                    raise serializers.ValidationError('Logo file extension does not match image format.')
                width, height = image.size
                if width < 16 or height < 16 or width > 2000 or height > 2000:
                    raise serializers.ValidationError('Logo dimensions must be between 16x16 and 2000x2000 pixels.')
                image.verify()
    except serializers.ValidationError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        ValueError,
        SyntaxError,
    ) as exc:
        raise serializers.ValidationError('Invalid or corrupted logo image.') from exc
    finally:
        uploaded_file.seek(0)
    return uploaded_file


class AdminStoreConfigurationSerializer(serializers.ModelSerializer):
    store_logo_url = serializers.SerializerMethodField()
    clear_logo = serializers.BooleanField(write_only=True, required=False, default=False)
    missing_invoice_fields = serializers.SerializerMethodField()
    invoice_ready = serializers.SerializerMethodField()

    class Meta:
        model = StoreConfiguration
        fields = (
            'store_name',
            'store_logo',
            'store_logo_url',
            'clear_logo',
            'address_line_1',
            'address_line_2',
            'city',
            'state',
            'postal_code',
            'country',
            'phone',
            'email',
            'gstin',
            'invoice_prefix',
            'missing_invoice_fields',
            'invoice_ready',
            'updated_at',
        )
        read_only_fields = ('store_logo_url', 'missing_invoice_fields', 'invoice_ready', 'updated_at')
        extra_kwargs = {
            'store_logo': {'required': False, 'allow_null': True, 'write_only': True},
            'store_name': {'required': False, 'allow_blank': True},
            'address_line_1': {'required': False, 'allow_blank': True},
            'address_line_2': {'required': False, 'allow_blank': True},
            'city': {'required': False, 'allow_blank': True},
            'state': {'required': False, 'allow_blank': True},
            'postal_code': {'required': False, 'allow_blank': True},
            'country': {'required': False, 'allow_blank': True},
            'phone': {'required': False, 'allow_blank': True},
            'email': {'required': False, 'allow_blank': True},
            'gstin': {'required': False, 'allow_blank': True},
            'invoice_prefix': {'required': False, 'allow_blank': False},
        }

    def get_store_logo_url(self, obj):
        if not obj or not getattr(obj, 'store_logo', None):
            return ''
        try:
            url = obj.store_logo.url
        except ValueError:
            return ''
        request = self.context.get('request')
        return request.build_absolute_uri(url) if request and url.startswith('/') else url

    def get_missing_invoice_fields(self, obj):
        return obj.missing_invoice_fields() if obj else StoreConfiguration().missing_invoice_fields()

    def get_invoice_ready(self, obj):
        return obj.is_invoice_ready if obj else False

    def validate_store_logo(self, value):
        if value is None:
            return value
        return _validate_store_logo(value)

    def validate_state(self, value):
        cleaned = (value or '').strip()
        if not cleaned:
            return ''
        canonical = get_canonical_state_name(cleaned)
        if canonical is None:
            raise serializers.ValidationError('Select a valid Indian state or union territory.')
        return canonical

    def validate_gstin(self, value):
        normalized = (value or '').strip().upper()
        if normalized and not GSTIN_REGEX.match(normalized):
            raise serializers.ValidationError('Enter a valid 15-character GSTIN.')
        return normalized

    def validate(self, attrs):
        attrs = super().validate(attrs)
        existing_state = self.instance.state if self.instance is not None else ''
        existing_gstin = self.instance.gstin if self.instance is not None else ''
        effective_state = attrs.get('state', existing_state)
        effective_gstin = attrs.get('gstin', existing_gstin)

        if effective_state and effective_gstin:
            expected_code = get_gst_state_code(effective_state)
            if expected_code and effective_gstin[:2] != expected_code:
                raise serializers.ValidationError({
                    'gstin': (
                        f'GSTIN state code ({effective_gstin[:2]}) does not match '
                        f'{effective_state} ({expected_code}).'
                    ),
                })
        return attrs

    def validate_invoice_prefix(self, value):
        normalized = (value or '').strip().upper()
        if not INVOICE_PREFIX_REGEX.match(normalized):
            raise serializers.ValidationError(
                'Invoice prefix must use uppercase letters, digits, hyphens, or slashes (max 16 chars).'
            )
        return normalized

    def update(self, instance, validated_data):
        clear_logo = validated_data.pop('clear_logo', False)
        new_logo = validated_data.pop('store_logo', serializers.empty)

        old_storage = instance.store_logo.storage if instance.store_logo else None
        old_logo_name = instance.store_logo.name if instance.store_logo else ''

        for field, value in validated_data.items():
            setattr(instance, field, value)

        if clear_logo and new_logo is serializers.empty:
            instance.store_logo = None
        elif new_logo is not serializers.empty:
            instance.store_logo = new_logo

        try:
            instance.save()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(getattr(exc, 'message_dict', {'non_field_errors': exc.messages})) from exc

        current_logo_name = instance.store_logo.name if instance.store_logo else ''
        if old_storage and old_logo_name and old_logo_name != current_logo_name:
            using = instance._state.db or 'default'

            def _delete_unreferenced_logo():
                if StoreConfiguration.objects.using(using).filter(store_logo=old_logo_name).exists():
                    return
                try:
                    from apps.invoices.models import OrderInvoice

                    if OrderInvoice.objects.using(using).filter(
                        seller_snapshot__store_logo_name=old_logo_name,
                    ).exists():
                        return
                except Exception:
                    # Preserve the old logo if reference verification cannot complete.
                    return
                try:
                    old_storage.delete(old_logo_name)
                except OSError:
                    return

            transaction.on_commit(_delete_unreferenced_logo, using=using)
        return instance
