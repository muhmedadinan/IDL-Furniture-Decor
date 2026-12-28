import hashlib
import logging
import os
import warnings
from io import BytesIO
from uuid import uuid4

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework import serializers

from common.indian_states import get_canonical_state_name, get_gst_state_code

from .models import GSTIN_REGEX, INVOICE_PREFIX_REGEX, StoreConfiguration


logger = logging.getLogger(__name__)

MAX_LOGO_SIZE = 2 * 1024 * 1024
ALLOWED_LOGO_FORMATS = {'JPEG': {'.jpg', '.jpeg'}, 'PNG': {'.png'}, 'WEBP': {'.webp'}}
CANONICAL_LOGO_EXTENSIONS = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp'}


def _asset_label(name):
    return hashlib.sha256(str(name).encode('utf-8')).hexdigest()[:12]


def _delete_logo_file_safely(storage, name, *, context):
    try:
        storage.delete(name)
    except Exception as exc:
        logger.warning(
            'Failed to delete %s store logo (asset=%s, exception=%s).',
            context,
            _asset_label(name),
            type(exc).__name__,
        )


def _is_store_logo_referenced_safely(logo_name, *, using, context):
    """Return True if logo is referenced or if the check fails (fail closed)."""
    try:
        if StoreConfiguration.objects.using(using).filter(store_logo=logo_name).exists():
            return True
        from apps.invoices.models import OrderInvoice

        if OrderInvoice.objects.using(using).filter(
            seller_snapshot__store_logo_name=logo_name,
        ).exists():
            return True
        return False
    except Exception as exc:
        logger.warning(
            'Skipped %s store logo cleanup (asset=%s, exception=%s).',
            context,
            _asset_label(logo_name),
            type(exc).__name__,
        )
        return True


def _schedule_old_logo_cleanup(storage, old_logo_name, *, using):
    if not storage or not old_logo_name:
        return

    def _cleanup():
        if _is_store_logo_referenced_safely(
            old_logo_name,
            using=using,
            context='previous',
        ):
            return
        _delete_logo_file_safely(storage, old_logo_name, context='previous')

    transaction.on_commit(_cleanup, using=using)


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
                if getattr(image, 'is_animated', False):
                    raise serializers.ValidationError('Animated logo images are not allowed.')
                if getattr(image, 'n_frames', 1) > 1:
                    raise serializers.ValidationError('Multiple-frame logo images are not allowed.')
                width, height = image.size
                if width < 16 or height < 16 or width > 2000 or height > 2000:
                    raise serializers.ValidationError('Logo dimensions must be between 16x16 and 2000x2000 pixels.')
                image.verify()

            uploaded_file.seek(0)
            with Image.open(uploaded_file) as image:
                image.load()
                image = ImageOps.exif_transpose(image)
                output = BytesIO()

                if image_format == 'JPEG':
                    image = image.convert('RGB')
                    image.save(output, format='JPEG', quality=90, optimize=True)
                elif image_format == 'PNG':
                    if image.mode not in ('RGB', 'RGBA', 'L', 'LA'):
                        image = image.convert('RGBA')
                    image.save(output, format='PNG', optimize=True)
                elif image_format == 'WEBP':
                    if image.mode not in ('RGB', 'RGBA'):
                        image = image.convert('RGBA')
                    image.save(output, format='WEBP', quality=90, method=6)

                new_filename = f'logo_{uuid4().hex}{CANONICAL_LOGO_EXTENSIONS[image_format]}'
                return ContentFile(output.getvalue(), name=new_filename)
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

    def update(self, instance, validated_data, *, pre_uploaded_logo_name=None):
        clear_logo = validated_data.pop('clear_logo', False)
        new_logo = validated_data.pop('store_logo', serializers.empty)

        old_storage = instance.store_logo.storage if instance.store_logo else None
        old_logo_name = instance.store_logo.name if instance.store_logo else ''

        for field, value in validated_data.items():
            setattr(instance, field, value)

        if clear_logo and new_logo is serializers.empty:
            instance.store_logo = None
        elif new_logo is not serializers.empty:
            if new_logo is None:
                instance.store_logo = None
            elif pre_uploaded_logo_name is not None:
                instance.store_logo.name = pre_uploaded_logo_name
                instance.store_logo._committed = True
            else:
                instance.store_logo = new_logo

        try:
            instance.save()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(getattr(exc, 'message_dict', {'non_field_errors': exc.messages})) from exc

        current_logo_name = instance.store_logo.name if instance.store_logo else ''
        if old_storage and old_logo_name and old_logo_name != current_logo_name:
            using = instance._state.db or 'default'
            _schedule_old_logo_cleanup(old_storage, old_logo_name, using=using)
        return instance
