import re
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework.exceptions import AuthenticationFailed
from rest_framework import serializers
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from .models import User, Address

import os
import warnings
from io import BytesIO
from uuid import uuid4
from PIL import Image, ImageOps, UnidentifiedImageError
from django.core.files.base import ContentFile


User = get_user_model()

class RegisterSerializer(serializers.Serializer):

    full_name = serializers.CharField(max_length=150)

    email = serializers.EmailField()

    password = serializers.CharField(
        write_only=True,
        validators=[validate_password]
    )

    confirm_password = serializers.CharField(
        write_only=True
    )

    accept_terms = serializers.BooleanField(
        write_only=True,
        required=True
    )

    def validate_email(self, value):
        value = value.strip().lower()

        existing_user = User.objects.filter(
            email__iexact=value
        ).first()

        if existing_user:
            if not existing_user.is_active:
                raise serializers.ValidationError(
                    "An account with this email is awaiting OTP verification. "
                    "Please verify your existing OTP or request a new OTP."
                )

            raise serializers.ValidationError(
                "This email is already registered."
            )

        return value

    def validate(self, attrs):

        # Check password confirmation
        if attrs['password'] != attrs['confirm_password']:
            raise serializers.ValidationError({
                'confirm_password': 'Passwords do not match.'
            })

        # Match the password rule shown in your design
        password = attrs['password']

        if len(password) < 8 or not re.search(r'[0-9]|[^A-Za-z0-9]', password):
            raise serializers.ValidationError({
                'password': 'Password must contain at least 8 characters and a numeral or symbol.'
            })

        # Check terms agreement
        if not attrs['accept_terms']:
            raise serializers.ValidationError({
                'accept_terms': 'You must accept the Terms of Service and Privacy Policy.'
            })

        return attrs

    def create(self, validated_data):

        full_name = validated_data.pop('full_name').strip()

        validated_data.pop('confirm_password')
        validated_data.pop('accept_terms')

        # Split full name into first name and last name
        name_parts = full_name.split(maxsplit=1)

        first_name = name_parts[0]
        last_name = name_parts[1] if len(name_parts) > 1 else ''

        email = validated_data['email']

        # Generate a unique username from the email
        base_username = re.sub(
            r'[^a-zA-Z0-9@.+_-]',
            '',
            email.split('@')[0]
        )[:140] or 'customer'

        username = base_username
        counter = 1

        while User.objects.filter(username=username).exists():
            username = f'{base_username}{counter}'
            counter += 1

        # Create inactive customer account
        user = User.objects.create_user(
            username=username,
            email=email,
            password=validated_data['password'],
            first_name=first_name,
            last_name=last_name,
            role='customer',
            is_active=False
        )

        return user



class VerifyOTPSerializer(serializers.Serializer):
    # email: Identifies which customer's OTP we need to verify.
    email = serializers.EmailField()

    # otp: Accepts the six-digit OTP.
    otp = serializers.CharField(
        min_length=6,
        max_length=6,
        trim_whitespace=True
    )

    def validate_otp(self, value):
        # isdigit(): Ensures the OTP contains only numbers.
        if not value.isdigit():
            raise serializers.ValidationError(
                "OTP must contain exactly 6 digits."
            )

        return value

class ResendOTPSerializer(serializers.Serializer):
    email = serializers.EmailField()

class CustomerLoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(
        write_only=True,
        trim_whitespace=False
    )


class AdminLoginSerializer(CustomerLoginSerializer):
    pass


class GoogleCredentialSerializer(serializers.Serializer):
    credential = serializers.CharField(write_only=True, trim_whitespace=True, max_length=8192)

    def validate(self, attrs):
        if not isinstance(self.initial_data, dict) or set(self.initial_data) != {'credential'}:
            raise serializers.ValidationError('Only a Google credential is accepted.')
        return attrs


class CurrentUserTokenRefreshSerializer(TokenRefreshSerializer):
    """Refresh only while the account remains active and unblocked."""

    def validate(self, attrs):
        refresh = self.token_class(attrs["refresh"])
        user_id = refresh.payload.get(api_settings.USER_ID_CLAIM)
        user = None

        if user_id is not None:
            user = User.objects.filter(
                **{api_settings.USER_ID_FIELD: user_id}
            ).first()

        allowed_roles = {role for role, _ in User.ROLE_CHOICES}
        if (
            user is None
            or not api_settings.USER_AUTHENTICATION_RULE(user)
            or user.is_blocked
            or user.role not in allowed_roles
        ):
            raise AuthenticationFailed(
                self.error_messages["no_active_account"],
                code="no_active_account",
            )

        data = {"access": str(refresh.access_token)}

        if api_settings.ROTATE_REFRESH_TOKENS:
            if api_settings.BLACKLIST_AFTER_ROTATION:
                try:
                    refresh.blacklist()
                except AttributeError:
                    pass

            refresh.set_jti()
            refresh.set_exp()
            refresh.set_iat()
            refresh.outstand()
            data["refresh"] = str(refresh)

        return data

class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()

class VerifyResetOTPSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.CharField(
        min_length=6,
        max_length=6,
        trim_whitespace=True
    )

    def validate_otp(self, value):
        if not value.isdigit():
            raise serializers.ValidationError(
                "OTP must contain exactly 6 digits."
            )
        return value

class ResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()
    reset_token = serializers.CharField(
        write_only=True
    )
    new_password = serializers.CharField(
        write_only=True,
        min_length=8
    )
    confirm_password = serializers.CharField(
        write_only=True
    )

    def validate_new_password(self, value):

        validate_password(value)

        if not re.search(r'[0-9]|[^A-Za-z0-9]', value):
            raise serializers.ValidationError(
                "Password must contain at least one number or symbol."
            )

        return value

    def validate(self, attrs):

        if attrs['new_password'] != attrs['confirm_password']:
            raise serializers.ValidationError({
                "confirm_password": "Passwords do not match."
            })

        return attrs


class ChangePasswordSerializer(serializers.Serializer):

    old_password = serializers.CharField(
        write_only=True,
        trim_whitespace=False
    )

    new_password = serializers.CharField(
        write_only=True,
        min_length=8
    )

    confirm_password = serializers.CharField(
        write_only=True,
        trim_whitespace=False
    )

    def validate_new_password(self, value):

        validate_password(value)

        if not re.search(r'[0-9]|[^A-Za-z0-9]', value):
            raise serializers.ValidationError(
                "Password must contain at least one number or symbol."
            )

        return value

    def validate(self, attrs):

        if attrs['new_password'] != attrs['confirm_password']:
            raise serializers.ValidationError({
                "confirm_password": "Passwords do not match."
            })

        if attrs['old_password'] == attrs['new_password']:
            raise serializers.ValidationError({
                "new_password": "New password must be different from old password."
            })

        return attrs


class CustomerProfileSerializer(serializers.ModelSerializer):

    # Creating custom field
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

    # combine first name and last name can return full name
    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}".strip()

    def get_profile_image(self, obj):
        if not obj.profile_image:
            return None

        image_url = obj.profile_image.url
        request = self.context.get('request')
        return request.build_absolute_uri(image_url) if request else image_url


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


class EditCustomerProfileSerializer(serializers.ModelSerializer):

    full_name = serializers.CharField(
        required=True,
        max_length=150
    )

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

    # Split full name after update the django User model first_name and last_name.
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

        # 1. Maximum file size: 5 MB
        MAX_FILE_SIZE = 5 * 1024 * 1024

        if value.size > MAX_FILE_SIZE:
            raise serializers.ValidationError(
                "Image size cannot exceed 5 MB."
            )

        # 2. Allowed actual image formats and extensions
        ALLOWED_FORMATS = {
            'JPEG': '.jpg',
            'PNG': '.png',
            'WEBP': '.webp',
        }

        try:
            # 3. Verify actual image content
            value.seek(0)

            with warnings.catch_warnings():
                warnings.simplefilter(
                    'error',
                    Image.DecompressionBombWarning
                )

                with Image.open(value) as image:

                    actual_format = image.format

                    if actual_format not in ALLOWED_FORMATS:
                        raise serializers.ValidationError(
                            "Only JPG, PNG and WEBP images are allowed."
                        )

                    # 4. Check file extension against actual format
                    extension = os.path.splitext(value.name)[1].lower()

                    expected_extension = ALLOWED_FORMATS[actual_format]

                    allowed_extensions = {
                        'JPEG': {'.jpg', '.jpeg'},
                        'PNG': {'.png'},
                        'WEBP': {'.webp'},
                    }

                    if extension not in allowed_extensions[actual_format]:
                        raise serializers.ValidationError(
                            "File extension does not match image format."
                        )

                    # 5. Reject animated images
                    if getattr(image, 'is_animated', False):
                        raise serializers.ValidationError(
                            "Animated images are not allowed."
                        )

                    if getattr(image, 'n_frames', 1) > 1:
                        raise serializers.ValidationError(
                            "Multiple-frame images are not allowed."
                        )

                    # 6. Check image dimensions
                    width, height = image.size

                    if width < 100 or height < 100:
                        raise serializers.ValidationError(
                            "Image dimensions must be at least 100x100 pixels."
                        )

                    if width > 4000 or height > 4000:
                        raise serializers.ValidationError(
                            "Image dimensions cannot exceed 4000x4000 pixels."
                        )

                    # 7. Verify image structure
                    image.verify()

                # 8. Reopen and fully decode image
                value.seek(0)

                with Image.open(value) as image:
                    image.load()

                    # Correct image orientation using EXIF
                    image = ImageOps.exif_transpose(image)

                    # Re-encode image to remove original metadata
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

                        image.save(
                            output,
                            format='PNG',
                            optimize=True
                        )

                    elif actual_format == 'WEBP':
                        if image.mode not in ('RGB', 'RGBA'):
                            image = image.convert('RGBA')

                        image.save(
                            output,
                            format='WEBP',
                            quality=90,
                            method=6
                        )

                    # Generate a safe, unique filename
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


class EmailChangeRequestSerializer(serializers.Serializer):

    new_email = serializers.EmailField()

    def validate_new_email(self, value):
        user = self.context['request'].user

        # Prevent using the current email again.
        if value.lower() == user.email.lower():
            raise serializers.ValidationError(
                "This is already your current email address."
            )

        # Prevent using another customer's email.
        if User.objects.filter(email__iexact=value).exclude(
            pk=user.pk
        ).exists():
            raise serializers.ValidationError(
                "This email address is already registered."
            )

        return value.lower()


class VerifyEmailChangeOTPSerializer(serializers.Serializer):

    otp = serializers.CharField(
        min_length=6,
        max_length=6
    )

    def validate_otp(self, value):
        if not value.isdigit():
            raise serializers.ValidationError(
                "OTP must contain exactly 6 digits."
            )

        return value


