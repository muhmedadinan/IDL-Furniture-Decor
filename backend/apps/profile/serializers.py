import os
import warnings
from io import BytesIO
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework import serializers


User = get_user_model()


class CustomerProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    profile_image = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'full_name',
            'email',
            'username',
            'role',
            'profile_image',
        ]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}".strip()

    def get_profile_image(self, obj):
        if not obj.profile_image:
            return None

        image_url = obj.profile_image.url
        request = self.context.get('request')
        return request.build_absolute_uri(image_url) if request else image_url


class EditCustomerProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(required=True, max_length=150)

    class Meta:
        model = User
        fields = ['full_name']

    def validate_full_name(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError(
                "Full name cannot be empty."
            )

        if len(value.split()) < 2:
            raise serializers.ValidationError(
                "Please enter your first name and last name."
            )

        return value

    def update(self, instance, validated_data):
        full_name = validated_data.pop('full_name')
        name_parts = full_name.split()
        instance.first_name = name_parts[0]
        instance.last_name = ' '.join(name_parts[1:])
        instance.save()
        return instance


class ProfileImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['profile_image']

    def validate_profile_image(self, value):
        max_file_size = 5 * 1024 * 1024
        if value.size > max_file_size:
            raise serializers.ValidationError(
                "Image size cannot exceed 5 MB."
            )

        allowed_formats = {
            'JPEG': '.jpg',
            'PNG': '.png',
            'WEBP': '.webp',
        }

        try:
            value.seek(0)

            with warnings.catch_warnings():
                warnings.simplefilter(
                    'error',
                    Image.DecompressionBombWarning
                )

                with Image.open(value) as image:
                    actual_format = image.format
                    if actual_format not in allowed_formats:
                        raise serializers.ValidationError(
                            "Only JPG, PNG and WEBP images are allowed."
                        )

                    extension = os.path.splitext(value.name)[1].lower()
                    expected_extension = allowed_formats[actual_format]
                    allowed_extensions = {
                        'JPEG': {'.jpg', '.jpeg'},
                        'PNG': {'.png'},
                        'WEBP': {'.webp'},
                    }

                    if extension not in allowed_extensions[actual_format]:
                        raise serializers.ValidationError(
                            "File extension does not match image format."
                        )

                    if getattr(image, 'is_animated', False):
                        raise serializers.ValidationError(
                            "Animated images are not allowed."
                        )

                    if getattr(image, 'n_frames', 1) > 1:
                        raise serializers.ValidationError(
                            "Multiple-frame images are not allowed."
                        )

                    width, height = image.size
                    if width < 100 or height < 100:
                        raise serializers.ValidationError(
                            "Image dimensions must be at least 100x100 pixels."
                        )

                    if width > 4000 or height > 4000:
                        raise serializers.ValidationError(
                            "Image dimensions cannot exceed 4000x4000 pixels."
                        )

                    image.verify()

                value.seek(0)
                with Image.open(value) as image:
                    image.load()
                    image = ImageOps.exif_transpose(image)
                    output = BytesIO()

                    if actual_format == 'JPEG':
                        image = image.convert('RGB')
                        image.save(
                            output,
                            format='JPEG',
                            quality=90,
                            optimize=True
                        )
                    elif actual_format == 'PNG':
                        if image.mode not in ('RGB', 'RGBA', 'L', 'LA'):
                            image = image.convert('RGBA')
                        image.save(output, format='PNG', optimize=True)
                    elif actual_format == 'WEBP':
                        if image.mode not in ('RGB', 'RGBA'):
                            image = image.convert('RGBA')
                        image.save(
                            output,
                            format='WEBP',
                            quality=90,
                            method=6
                        )

                    new_filename = (
                        f"profile_{uuid4().hex}{expected_extension}"
                    )
                    return ContentFile(
                        output.getvalue(),
                        name=new_filename
                    )

        except serializers.ValidationError:
            raise
        except (
            UnidentifiedImageError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
            OSError,
            ValueError,
            SyntaxError
        ):
            raise serializers.ValidationError(
                "Invalid, corrupted or unsafe image file."
            )
        finally:
            value.seek(0)


class AdminCustomerSerializer(serializers.ModelSerializer):
    """Read-only customer data exposed to authorized administrators."""

    full_name = serializers.SerializerMethodField()
    profile_image = serializers.SerializerMethodField()
    account_status = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'first_name',
            'last_name',
            'full_name',
            'email',
            'profile_image',
            'is_active',
            'is_blocked',
            'account_status',
            'date_joined',
        ]
        read_only_fields = fields

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}".strip()

    def get_profile_image(self, obj):
        if not obj.profile_image:
            return None

        image_url = obj.profile_image.url
        request = self.context.get('request')
        return request.build_absolute_uri(image_url) if request else image_url

    def get_account_status(self, obj):
        if obj.is_blocked:
            return 'blocked'
        return 'active' if obj.is_active else 'inactive'
