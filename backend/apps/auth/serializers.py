import re
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework.exceptions import AuthenticationFailed
from rest_framework import serializers
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from .models import User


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


