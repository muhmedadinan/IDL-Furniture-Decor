import secrets
import hashlib

from datetime import timedelta
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.contrib.auth.hashers import make_password, check_password

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.pagination import PageNumberPagination
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .models import (
    User,
    OTPVerification, 
    PasswordResetToken, 
    Address,
)
from .serializers import (
    RegisterSerializer, 
    VerifyOTPSerializer, 
    ResendOTPSerializer, 
    ForgotPasswordSerializer, 
    VerifyResetOTPSerializer,
    ResetPasswordSerializer,
    ChangePasswordSerializer,
    CustomerProfileSerializer,
    EditCustomerProfileSerializer,
    ProfileImageSerializer,
    AddressSerializer,
    EmailChangeRequestSerializer,
    VerifyEmailChangeOTPSerializer,
    CurrentUserTokenRefreshSerializer,
    AdminCustomerSerializer,
)

from .services.email_service import (
    send_registration_otp, 
    send_password_reset_otp,
    send_email_change_otp,
)
from .services.otp_security import can_send_otp, record_failed_otp_attempt
from .permissions import IsAdminUser, IsCustomerUser
from django.contrib.auth import get_user_model, authenticate
from rest_framework_simplejwt.tokens import RefreshToken
from .serializers import CustomerLoginSerializer, AdminLoginSerializer
import logging
import re
from uuid import uuid4
from django.db import IntegrityError
from rest_framework.throttling import ScopedRateThrottle
from .services.google_identity import GoogleIdentityError, verify_google_credential
from .serializers import GoogleCredentialSerializer
logger = logging.getLogger(__name__)


User = get_user_model()

# Create your views here.
class RegisterAPIView(APIView):

    permission_classes = [AllowAny]
    throttle_scope = 'registration'

    def post(self, request):

        serializer = RegisterSerializer(data=request.data)

        # 1. Validate registration data
        if not serializer.is_valid():
            return Response(
                {
                    "success": False,
                    "message": "Registration failed.",
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        try:

            with transaction.atomic():

                # 2. Create inactive customer account
                user = serializer.save()

                # 3. Generate a secure six-digit OTP
                otp = f"{secrets.randbelow(1000000):06d}"

                # 4. Hash OTP using SHA-256
                otp_hash = hashlib.sha256(
                    otp.encode()
                ).hexdigest()

                # 5. Store hashed OTP in database
                OTPVerification.objects.create(
                    user=user,
                    otp_hash=otp_hash,
                    purpose='registration',
                    expires_at=timezone.now() + timedelta(minutes=5)
                )

                # 6. Send OTP to customer's email
                email_sent = send_registration_otp(
                    user.email,
                    otp
                )

                # 7. Handle email delivery failure
                if email_sent is False:
                    raise Exception(
                        "Unable to send registration OTP email."
                    )

            # 8. Return successful response
            return Response(
                {
                    "success": True,
                    "message": "Registration successful. OTP sent to your email.",
                    "email": user.email,
                    "otp_expiry_seconds": 300
                },
                status=status.HTTP_201_CREATED
            )

        except Exception:
            return Response(
                {
                    "success": False,
                    "message": "Registration failed. Please try again later."
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class VerifyOTPAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'otp_verify'

    def post(self, request):

        email = request.data.get('email', '').strip().lower()
        otp = request.data.get('otp', '').strip()

        # 1. Validate required fields
        if not email or not otp:
            return Response(
                {
                    "success": False,
                    "message": "Email and OTP are required."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 2. Validate OTP format
        if len(otp) != 6 or not otp.isdigit():
            return Response(
                {
                    "success": False,
                    "message": "OTP must contain exactly 6 digits."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 3. Find customer
        user = User.objects.filter(
            email__iexact=email,
            role='customer'
        ).first()

        if not user:
            return Response(
                {
                    "success": False,
                    "message": "Invalid or expired OTP."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # 4. Prevent repeated registration verification
        if user.is_active:
            return Response(
                {
                    "success": False,
                    "message": "This email is already verified. Please log in."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():

            # 5. Get latest valid registration OTP
            otp_record = OTPVerification.objects.select_for_update().filter(
                user=user,
                purpose='registration',
                is_used=False,
                expires_at__gt=timezone.now()
            ).order_by('-created_at').first()

            if not otp_record:
                return Response(
                    {
                        "success": False,
                        "message": "Invalid or expired OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            # 6. Check maximum attempts
            if otp_record.attempt_count >= 5:
                otp_record.is_used = True
                otp_record.save(update_fields=['is_used'])

                return Response(
                    {
                        "success": False,
                        "message": "Maximum OTP attempts exceeded. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            # 7. Hash submitted OTP
            submitted_hash = hashlib.sha256(
                otp.encode()
            ).hexdigest()

            # 8. Compare OTP hashes
            if submitted_hash != otp_record.otp_hash:

                record_failed_otp_attempt(otp_record)

                return Response(
                    {
                        "success": False,
                        "message": "Invalid or expired OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            # 9. Mark OTP as used
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])

            # 10. Activate customer
            user.is_active = True
            user.save(update_fields=['is_active'])

        # 11. Return success response
        return Response(
            {
                "success": True,
                "message": "Email verified successfully. Your account is now active."
            },
            status=status.HTTP_200_OK
        )


class ResendOTPAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'otp_resend'

    def post(self, request):

        email = request.data.get('email', '').strip().lower()

        if not email:
            return Response(
                {
                    "success": False,
                    "message": "Email is required."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        user = User.objects.filter(
            email__iexact=email,
            is_active=False,
            role='customer'
        ).first()

        if not user:
            return Response(
                {
                    "success": False,
                    "message": "Unable to resend OTP. Please check your email."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # STEP 1: Check OTP resend limit.
        allowed, error_message = can_send_otp(
            user=user,
            purpose='registration'
        )

        if not allowed:
            return Response(
                {
                    "success": False,
                    "message": error_message
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )

        # STEP 2: Generate a secure 6-digit OTP.
        otp = f"{secrets.randbelow(1000000):06d}"

        # STEP 3: Hash the OTP.
        otp_hash = hashlib.sha256(otp.encode()).hexdigest()

        # STEP 4: Set OTP expiry to 5 minutes.
        expires_at = timezone.now() + timedelta(minutes=5)

        # STEP 5: Invalidate previous registration OTPs.
        OTPVerification.objects.filter(
            user=user,
            purpose='registration',
            is_used=False
        ).update(is_used=True)

        # STEP 6: Create the new OTP record.
        OTPVerification.objects.create(
            user=user,
            otp_hash=otp_hash,
            purpose='registration',
            expires_at=expires_at,
            last_sent_at=timezone.now(),
            attempt_count=0
        )

        # STEP 7: Send OTP to the customer's email.
        try:
            send_registration_otp(user.email, otp)

        except Exception:
            return Response(
                {
                    "success": False,
                    "message": "Unable to send OTP email. Please try again."
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )

        return Response(
            {
                "success": True,
                "message": "A new OTP has been sent to your email.",
                "expires_in": 300
            },
            status=status.HTTP_200_OK
        )


class CustomerLoginAPIView(APIView):

    permission_classes = [AllowAny]
    throttle_scope = 'customer_login'

    def post(self, request):

        serializer = CustomerLoginSerializer(data=request.data)

        if not serializer.is_valid():
            return Response({
                "success": False,
                "message": "Invalid input.",
                "errors": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        password = serializer.validated_data['password']

        try:
            user = User.objects.get(email__iexact=email)
        except User.DoesNotExist:
            return Response({
                "success": False,
                "message": "Invalid email or password."
            }, status=status.HTTP_401_UNAUTHORIZED)

        # Check email verification
        if not user.is_active:
            return Response({
                "success": False,
                "message": "Please verify your email before logging in."
            }, status=status.HTTP_403_FORBIDDEN)

        # Check blocked account
        if user.is_blocked:
            return Response({
                "success": False,
                "message": "Your account has been blocked. Please contact support."
            }, status=status.HTTP_403_FORBIDDEN)

        # Check password
        authenticated_user = authenticate(
            request,
            username=user.email,
            password=password
        )

        if authenticated_user is None:
            return Response({
                "success": False,
                "message": "Invalid email or password."
            }, status=status.HTTP_401_UNAUTHORIZED)

        # Generate JWT tokens
        refresh = RefreshToken.for_user(user)

        return Response({
            "success": True,
            "message": "Login successful.",
            "tokens": {
                "refresh": str(refresh),
                "access": str(refresh.access_token)
            },
            "user": {
                "id": user.id,
                "full_name": f"{user.first_name} {user.last_name}".strip(),
                "email": user.email,
                "role": user.role
            }
        }, status=status.HTTP_200_OK)


def _customer_auth_response(user, message="Login successful."):
    refresh = RefreshToken.for_user(user)
    return Response({
        "success": True,
        "message": message,
        "tokens": {"refresh": str(refresh), "access": str(refresh.access_token)},
        "user": {
            "id": user.id,
            "full_name": f"{user.first_name} {user.last_name}".strip(),
            "email": user.email,
            "role": user.role,
        },
    }, status=status.HTTP_200_OK)


def _split_google_name(full_name):
    parts = full_name.split(maxsplit=1)
    return (parts[0][:150], parts[1][:150] if len(parts) > 1 else "") if parts else ("", "")


class GoogleAuthenticationAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "google_auth"

    def post(self, request):
        serializer = GoogleCredentialSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"success": False, "message": "Invalid input.", "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        try:
            identity = verify_google_credential(serializer.validated_data["credential"])
        except Exception as error:
            from django.core.exceptions import ImproperlyConfigured
            if isinstance(error, ImproperlyConfigured):
                logger.error("Google authentication is not configured.")
                return Response({"success": False, "message": "Google sign-in is temporarily unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            return Response({"success": False, "message": "Google sign-in could not be verified. Please try again."}, status=status.HTTP_401_UNAUTHORIZED)

        if not identity.email_is_authoritative:
            return Response({
                "success": False,
                "code": "google_provider_not_supported",
                "message": "Google sign-in is available for verified Gmail and Google Workspace accounts. Use email and password for other providers; you can connect Google later from Account Security.",
            }, status=status.HTTP_403_FORBIDDEN)

        try:
            with transaction.atomic():
                user = User.objects.select_for_update().filter(google_subject=identity.subject).first()
                if user:
                    if user.role != "customer" or user.is_staff or user.is_superuser or not user.is_active or user.is_blocked:
                        return Response({"success": False, "message": "This account cannot sign in with Google."}, status=status.HTTP_403_FORBIDDEN)
                    return _customer_auth_response(user)

                user = User.objects.select_for_update().filter(email__iexact=identity.email).first()
                if user:
                    if user.role != "customer" or user.is_staff or user.is_superuser or user.is_blocked or not user.is_active:
                        return Response({"success": False, "message": "This account cannot sign in with Google."}, status=status.HTTP_403_FORBIDDEN)
                    return Response({
                        "success": False,
                        "message": "Google sign-in could not be completed. Sign in with your existing method and connect Google from Account Security.",
                    }, status=status.HTTP_409_CONFLICT)

                first_name, last_name = _split_google_name(identity.full_name)
                username_base = re.sub(r"[^a-zA-Z0-9@.+_-]", "", identity.email.split("@", 1)[0])[:130] or "google-customer"
                username = f"{username_base}-{uuid4().hex[:10]}"
                user = User.objects.create_user(
                    username=username,
                    email=identity.email,
                    password=None,
                    first_name=first_name,
                    last_name=last_name,
                    role="customer",
                    is_active=True,
                    google_subject=identity.subject,
                )
                user.set_unusable_password()
                user.save(update_fields=["password"])

                return _customer_auth_response(user, "Google sign-in successful.")
        except IntegrityError:
            # Unique subject/email constraints arbitrate simultaneous identity creation.
            user = User.objects.filter(google_subject=identity.subject).first()
            if (
                user
                and user.role == "customer"
                and not user.is_staff
                and not user.is_superuser
                and user.is_active
                and not user.is_blocked
            ):
                return _customer_auth_response(user)
            return Response({"success": False, "message": "This account could not be connected. Please sign in with your existing method."}, status=status.HTTP_409_CONFLICT)


class GoogleAccountLinkAPIView(APIView):
    permission_classes = [IsCustomerUser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "google_linking"
    conflict_message = "This Google account cannot be connected. Please verify the account and try again."

    def get(self, request):
        if request.user.is_staff or request.user.is_superuser:
            return Response({"success": False, "message": "This account cannot connect Google."}, status=status.HTTP_403_FORBIDDEN)
        return Response({"success": True, "connected": bool(request.user.google_subject)}, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = GoogleCredentialSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"success": False, "message": "Invalid input.", "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        try:
            identity = verify_google_credential(serializer.validated_data["credential"])
        except Exception as error:
            from django.core.exceptions import ImproperlyConfigured
            if isinstance(error, ImproperlyConfigured):
                return Response({"success": False, "message": "Google linking is temporarily unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            return Response({"success": False, "message": "Google account could not be verified."}, status=status.HTTP_401_UNAUTHORIZED)

        try:
            with transaction.atomic():
                user = User.objects.select_for_update().get(pk=request.user.pk)
                if user.role != "customer" or user.is_staff or user.is_superuser or user.is_blocked or not user.is_active:
                    return Response({"success": False, "message": "This account cannot connect Google."}, status=status.HTTP_403_FORBIDDEN)
                if user.google_subject and user.google_subject != identity.subject:
                    return Response({"success": False, "message": self.conflict_message}, status=status.HTTP_409_CONFLICT)
                linked_user = User.objects.select_for_update().filter(google_subject=identity.subject).exclude(pk=user.pk).exists()
                if linked_user:
                    return Response({"success": False, "message": self.conflict_message}, status=status.HTTP_409_CONFLICT)
                if not user.google_subject:
                    user.google_subject = identity.subject
                    user.save(update_fields=["google_subject"])
        except IntegrityError:
            return Response({"success": False, "message": self.conflict_message}, status=status.HTTP_409_CONFLICT)
        return Response({"success": True, "connected": True, "message": "Google account connected successfully."}, status=status.HTTP_200_OK)


class AdminLoginAPIView(APIView):

    permission_classes = [AllowAny]
    throttle_scope = 'admin_login'

    def post(self, request):

        serializer = AdminLoginSerializer(data=request.data)

        if not serializer.is_valid():
            return Response({
                "success": False,
                "message": "Invalid input.",
                "errors": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        password = serializer.validated_data['password']
        user_record = User.objects.filter(email__iexact=email).first()
        if user_record is None:
            return Response({
                "success": False,
                "message": "Invalid email or password."
            }, status=status.HTTP_401_UNAUTHORIZED)

        user = authenticate(
            request,
            username=user_record.email,
            password=password
        )

        if (
            user is None
            or not user.is_active
            or user.is_blocked
            or user.role != 'admin'
        ):
            return Response({
                "success": False,
                "message": "Invalid email or password."
            }, status=status.HTTP_401_UNAUTHORIZED)

        refresh = RefreshToken.for_user(user)

        return Response({
            "success": True,
            "message": "Login successful.",
            "tokens": {
                "refresh": str(refresh),
                "access": str(refresh.access_token)
            },
            "user": {
                "id": user.id,
                "full_name": f"{user.first_name} {user.last_name}".strip(),
                "email": user.email,
                "role": user.role
            }
        }, status=status.HTTP_200_OK)


class AdminCustomerPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data):
        return Response({
            "success": True,
            "message": "Customers retrieved successfully.",
            "count": self.page.paginator.count,
            "page": self.page.number,
            "page_size": self.get_page_size(self.request),
            "total_pages": self.page.paginator.num_pages,
            "next": self.get_next_link(),
            "previous": self.get_previous_link(),
            "customers": data,
        }, status=status.HTTP_200_OK)


class AdminCustomerListAPIView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        customers = User.objects.filter(
            role='customer',
            is_superuser=False,
        )

        search = request.query_params.get('search', '').strip()
        if search:
            customers = customers.filter(
                Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(email__icontains=search)
            )

        customers = customers.order_by('-date_joined', '-id')
        paginator = AdminCustomerPagination()
        page = paginator.paginate_queryset(customers, request, view=self)
        serializer = AdminCustomerSerializer(
            page,
            many=True,
            context={"request": request},
        )
        return paginator.get_paginated_response(serializer.data)


class AdminCustomerDetailAPIView(APIView):
    permission_classes = [IsAdminUser]

    @staticmethod
    def get_customer(customer_id):
        return User.objects.filter(
            id=customer_id,
            role='customer',
            is_superuser=False,
        ).first()

    def get(self, request, customer_id):
        customer = self.get_customer(customer_id)
        if customer is None:
            return Response({
                "success": False,
                "message": "Customer not found.",
            }, status=status.HTTP_404_NOT_FOUND)

        serializer = AdminCustomerSerializer(
            customer,
            context={"request": request},
        )
        return Response({
            "success": True,
            "message": "Customer retrieved successfully.",
            "customer": serializer.data,
        }, status=status.HTTP_200_OK)


class AdminCustomerBlockAPIView(APIView):
    permission_classes = [IsAdminUser]
    blocked_value = True
    success_message = "Customer blocked successfully."
    already_message = "Customer is already blocked."

    def post(self, request, customer_id):
        customer = AdminCustomerDetailAPIView.get_customer(customer_id)
        if customer is None:
            return Response({
                "success": False,
                "message": "Customer not found.",
            }, status=status.HTTP_404_NOT_FOUND)

        if customer.is_blocked != self.blocked_value:
            customer.is_blocked = self.blocked_value
            customer.save(update_fields=['is_blocked'])
            message = self.success_message
        else:
            message = self.already_message

        return Response({
            "success": True,
            "message": message,
            "customer": {
                "id": customer.id,
                "is_blocked": customer.is_blocked,
            },
        }, status=status.HTTP_200_OK)


class AdminCustomerUnblockAPIView(AdminCustomerBlockAPIView):
    blocked_value = False
    success_message = "Customer unblocked successfully."
    already_message = "Customer is already unblocked."


class RoleSpecificTokenObtainPairView(TokenObtainPairView):
    """Keep the legacy endpoint present without allowing generic login."""

    def post(self, request, *args, **kwargs):
        return Response({
            "success": False,
            "message": "Use the customer or admin login endpoint."
        }, status=status.HTTP_403_FORBIDDEN)


class CurrentUserTokenRefreshView(TokenRefreshView):
    serializer_class = CurrentUserTokenRefreshSerializer


class ForgotPasswordAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'forgot_password'

    def post(self, request):

        serializer = ForgotPasswordSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                {
                    "success": False,
                    "message": "Invalid input.",
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        email = serializer.validated_data["email"]

        User = get_user_model()

        user = User.objects.filter(email__iexact=email).first()

        # Keep the same response for existing and non-existing accounts.
        # This prevents account enumeration.
        generic_response = {
            "success": True,
            "message": (
                "If an eligible account exists, a password reset "
                "OTP will be sent to its email."
            ),
            "otp_expiry_seconds": 300
        }

        # Account does not exist or is not eligible.
        if not user or not user.is_active or user.is_blocked:
            return Response(
                generic_response,
                status=status.HTTP_200_OK
            )

        # STEP 1: Check OTP resend rate limiting.
        allowed, error_message = can_send_otp(
            user=user,
            purpose="password_reset"
        )

        # Do not return a different status or message here.
        # Otherwise, attackers could identify registered email addresses.
        if not allowed:
            return Response(
                generic_response,
                status=status.HTTP_200_OK
            )

        # STEP 2: Generate a secure six-digit OTP.
        otp = f"{secrets.randbelow(1000000):06d}"

        # STEP 3: Hash the OTP before storing it.
        otp_hash = make_password(otp)

        # STEP 4: Set OTP expiry to 5 minutes.
        now = timezone.now()
        expires_at = now + timedelta(minutes=5)

        otp_record = None

        try:
            # STEP 5: Create the new OTP record.
            otp_record = OTPVerification.objects.create(
                user=user,
                otp_hash=otp_hash,
                purpose="password_reset",
                expires_at=expires_at,
                last_sent_at=now,
                attempt_count=0
            )

            # STEP 6: Send OTP to the user's email.
            send_password_reset_otp(user.email, otp)

            # STEP 7: Invalidate previous unused password-reset OTPs.
            OTPVerification.objects.filter(
                user=user,
                purpose="password_reset",
                is_used=False
            ).exclude(
                id=otp_record.id
            ).update(
                is_used=True
            )

            return Response(
                generic_response,
                status=status.HTTP_200_OK
            )

        except Exception:
            # If email sending fails, remove the newly created OTP.
            # Previous OTPs remain untouched.
            if otp_record:
                otp_record.delete()

            return Response(
                {
                    "success": False,
                    "message": (
                        "Unable to process your request. "
                        "Please try again later."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )


class VerifyResetOTPAPIView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'otp_verify'

    def post(self, request):

        serializer = VerifyResetOTPSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                {
                    "success": False,
                    "message": "OTP verification failed.",
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        email = serializer.validated_data['email'].lower()
        otp = serializer.validated_data['otp']

        user = User.objects.filter(email__iexact=email).first()

        if not user:
            return Response(
                {
                    "success": False,
                    "message": "Invalid or expired OTP."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():

            otp_record = OTPVerification.objects.select_for_update().filter(
                user=user,
                purpose='password_reset',
                is_used=False,
                expires_at__gt=timezone.now()
            ).order_by('-created_at').first()

            if not otp_record:
                return Response(
                    {
                        "success": False,
                        "message": "Invalid or expired OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            if otp_record.attempt_count >= 5:
                otp_record.is_used = True
                otp_record.save(update_fields=['is_used'])

                return Response(
                    {
                        "success": False,
                        "message": "Maximum OTP attempts exceeded. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            if not check_password(otp, otp_record.otp_hash):
                record_failed_otp_attempt(otp_record)

                return Response(
                    {
                        "success": False,
                        "message": "Invalid or expired OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Mark OTP as used after successful verification.
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])

            # Generate a secure password-reset token.
            reset_token = secrets.token_urlsafe(32)

            token_hash = make_password(reset_token)

            PasswordResetToken.objects.filter(
                user=user,
                is_used=False
            ).update(is_used=True)

            PasswordResetToken.objects.create(
                user=user,
                token_hash=token_hash,
                expires_at=timezone.now() + timedelta(minutes=10)
            )

        return Response(
            {
                "success": True,
                "message": "OTP verified successfully.",
                "reset_token": reset_token,
                "expires_in": 600
            },
            status=status.HTTP_200_OK
        )


class ResetPasswordAPIView(APIView):

    permission_classes = [AllowAny]
    throttle_scope = 'password_reset'

    def post(self, request):

        serializer = ResetPasswordSerializer(data=request.data)

        if not serializer.is_valid():
            return Response({
                "success": False,
                "message": "Invalid input.",
                "errors": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        reset_token = serializer.validated_data['reset_token']
        new_password = serializer.validated_data['new_password']

        try:
            with transaction.atomic():

                user = User.objects.select_for_update().get(
                    email__iexact=email,
                    is_active=True
                )

                token_record = PasswordResetToken.objects.select_for_update().filter(
                    user=user,
                    is_used=False
                ).order_by('-created_at').first()

                if token_record is None:
                    return Response({
                        "success": False,
                        "message": "Invalid or expired reset token."
                    }, status=status.HTTP_400_BAD_REQUEST)

                # Check token expiry
                if timezone.now() >= token_record.expires_at:

                    token_record.is_used = True
                    token_record.save(update_fields=['is_used'])

                    return Response({
                        "success": False,
                        "message": "Reset token expired. Please verify OTP again."
                    }, status=status.HTTP_400_BAD_REQUEST)

                # Verify reset token
                if not check_password(
                    reset_token,
                    token_record.token_hash
                ):
                    return Response({
                        "success": False,
                        "message": "Invalid or expired reset token."
                    }, status=status.HTTP_400_BAD_REQUEST)

                # Update password securely
                user.set_password(new_password)
                user.save(update_fields=['password'])

                # Mark reset token as used
                token_record.is_used = True
                token_record.save(update_fields=['is_used'])

            return Response({
                "success": True,
                "message": "Password reset successfully. Please log in with your new password."
            }, status=status.HTTP_200_OK)

        except User.DoesNotExist:
            return Response({
                "success": False,
                "message": "Invalid or expired reset token."
            }, status=status.HTTP_400_BAD_REQUEST)


class ChangePasswordAPIView(APIView):

    permission_classes = [IsCustomerUser]

    def post(self, request):

        serializer = ChangePasswordSerializer(data=request.data)

        if not serializer.is_valid():
            return Response({
                "success": False,
                "message": "Invalid input.",
                "errors": serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        user = request.user

        old_password = serializer.validated_data['old_password']
        new_password = serializer.validated_data['new_password']

        # Check old password
        if not user.check_password(old_password):
            return Response({
                "success": False,
                "message": "Current password is incorrect."
            }, status=status.HTTP_400_BAD_REQUEST)

        # Update password securely
        user.set_password(new_password)
        user.save(update_fields=['password'])

        return Response({
            "success": True,
            "message": "Password changed successfully."
        }, status=status.HTTP_200_OK)


class CustomerProfileAPIView(APIView):

    permission_classes = [IsCustomerUser]

    def get(self, request):

        serializer = CustomerProfileSerializer(
            request.user,
            context={"request": request},
        )

        return Response({
            "success": True,
            "message": "Profile retrieved successfully.",
            "user": serializer.data
        }, status=status.HTTP_200_OK)

    def patch(self, request):

        serializer = EditCustomerProfileSerializer(
            request.user,
            data=request.data
        )

        if serializer.is_valid():
            serializer.save()

            profile_serializer = CustomerProfileSerializer(
                request.user,
                context={"request": request},
            )

            return Response({
                "success": True,
                "message": "Profile updated successfully.",
                "user": profile_serializer.data
            }, status=status.HTTP_200_OK)

        return Response({
            "success": False,
            "message": "Profile update failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)



class ProfileImageUploadAPIView(APIView):

    permission_classes = [IsCustomerUser]

    def post(self, request):

        # Capture the old image before updating
        old_image = request.user.profile_image

        old_image_name = (
            old_image.name if old_image else None
        )

        old_image_storage = (
            old_image.storage if old_image else None
        )

        serializer = ProfileImageSerializer(
            request.user,
            data=request.data
        )

        if serializer.is_valid():
            # Save the new image first
            serializer.save()

            # Delete old image only after successful save
            if (old_image_name and old_image_name != request.user.profile_image.name):
                try:
                    old_image_storage.delete(old_image_name)

                except Exception:
                    # Do not fail the successful upload
                    logger.exception(
                        "Failed to delete previous profile image."
                    )

            image_url = request.build_absolute_uri(
                request.user.profile_image.url
            )

            return Response({
                "success": True,
                "message": "Profile image uploaded successfully.",
                "profile_image": image_url
            }, status=status.HTTP_200_OK)

        return Response({
            "success": False,
            "message": "Profile image upload failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request):

        user = request.user

        # Check whether a profile image exists
        if not user.profile_image:
            return Response({
                "success": False,
                "message": "No profile image found."
            }, status=status.HTTP_404_NOT_FOUND)

        # Capture existing image details
        old_image_name = user.profile_image.name
        old_image_storage = user.profile_image.storage

        # Remove image reference from database first
        user.profile_image = None
        user.save(update_fields=['profile_image'])

        # Delete actual image file from storage
        try:
            old_image_storage.delete(old_image_name)

        except Exception:
            logger.exception(
                "Failed to delete profile image from storage."
            )

        return Response({
            "success": True,
            "message": "Profile image removed successfully.",
            "profile_image": None
        }, status=status.HTTP_200_OK)


class CustomerAddressListCreateAPIView(APIView):

    permission_classes = [IsCustomerUser]

    def get(self, request):

        # Retrieve only the logged-in customer's addresses
        addresses = Address.objects.filter(
            user=request.user
        ).order_by('-is_default', '-created_at')

        serializer = AddressSerializer(addresses, many=True)

        return Response({
            "success": True,
            "message": "Addresses retrieved successfully.",
            "total_addresses": addresses.count(),
            "addresses": serializer.data
        }, status=status.HTTP_200_OK)

    def post(self, request):

        serializer = AddressSerializer(data=request.data)

        if serializer.is_valid():

            is_first_address = not Address.objects.filter(
                user=request.user
            ).exists()

            # Associate address with logged-in customer
            address = serializer.save(user=request.user, is_default=is_first_address)

            # If this is the first address, make it default
            if not Address.objects.filter(
                user=request.user
            ).exclude(id=address.id).exists():

                address.is_default = True
                address.save(update_fields=['is_default'])

            return Response({
                "success": True,
                "message": "Address added successfully.",
                "address": AddressSerializer(address).data
            }, status=status.HTTP_201_CREATED)

        return Response({
            "success": False,
            "message": "Address creation failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)


class CustomerAddressDetailAPIView(APIView):

    permission_classes = [IsCustomerUser]

    def get_object(self, request, address_id):

        try:
            return Address.objects.get(
                id=address_id,
                user=request.user
            )

        except Address.DoesNotExist:
            return None

    def patch(self, request, address_id):

        address = self.get_object(request, address_id)

        if address is None:
            return Response({
                "success": False,
                "message": "Address not found."
            }, status=status.HTTP_404_NOT_FOUND)

        serializer = AddressSerializer(
            address,
            data=request.data,
            partial=True
        )

        if serializer.is_valid():

            serializer.save()

            return Response({
                "success": True,
                "message": "Address updated successfully.",
                "address": AddressSerializer(address).data
            }, status=status.HTTP_200_OK)

        return Response({
            "success": False,
            "message": "Address update failed.",
            "errors": serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, address_id):
        with transaction.atomic():

            address = Address.objects.select_for_update().filter(
                id=address_id,
                user=request.user
            ).first()

            if address is None:
                return Response(
                    {
                        "success": False,
                        "message": "Address not found."
                    },
                    status=status.HTTP_404_NOT_FOUND
                )

            was_default = address.is_default

            address.delete()

            if was_default:
                next_address = Address.objects.select_for_update().filter(
                    user=request.user
                ).order_by('-created_at', '-id').first()

                if next_address:
                    next_address.is_default = True
                    next_address.save(update_fields=['is_default', 'updated_at'])

        return Response(
            {
                "success": True,
                "message": "Address deleted successfully."
            },
            status=status.HTTP_200_OK
        )


class SetDefaultAddressAPIView(APIView):
    permission_classes = [IsCustomerUser]

    def patch(self, request, address_id):
        with transaction.atomic():

            # Lock this customer's address rows.
            addresses = Address.objects.select_for_update().filter(
                user=request.user
            )

            # Evaluate the queryset so the rows are locked.
            list(addresses.values_list('id', flat=True))

            # Find the requested address belonging to this customer.
            address = addresses.filter(id=address_id).first()

            if address is None:
                return Response(
                    {
                        "success": False,
                        "message": "Address not found."
                    },
                    status=status.HTTP_404_NOT_FOUND
                )

            # Remove the default status from all customer addresses.
            addresses.update(is_default=False)

            # Set the selected address as the default.
            address.is_default = True
            address.save(update_fields=['is_default', 'updated_at'])

        return Response(
            {
                "success": True,
                "message": "Default address updated successfully."
            },
            status=status.HTTP_200_OK
        )


class EmailChangeRequestAPIView(APIView):
    permission_classes = [IsCustomerUser]
    throttle_scope = 'otp_resend'

    def post(self, request):

        serializer = EmailChangeRequestSerializer(
            data=request.data,
            context={"request": request},
        )

        if not serializer.is_valid():
            return Response(
                {
                    "success": False,
                    "message": "Invalid input.",
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        new_email = serializer.validated_data["new_email"].strip().lower()

        user = request.user

        # STEP 1: Check whether the email is already registered.
        if User.objects.filter(email__iexact=new_email).exclude(
            id=user.id
        ).exists():
            return Response(
                {
                    "success": False,
                    "message": "This email address is already registered."
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # STEP 2: Check OTP resend rate limiting.
        allowed, error_message = can_send_otp(
            user=user,
            purpose="email_change"
        )

        if not allowed:
            return Response(
                {
                    "success": False,
                    "message": error_message
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )

        # STEP 3: Generate a secure six-digit OTP.
        otp = f"{secrets.randbelow(1000000):06d}"

        # STEP 4: Hash the OTP.
        otp_hash = make_password(otp)

        # STEP 5: Set OTP expiry to five minutes.
        now = timezone.now()
        expires_at = now + timedelta(minutes=5)

        otp_record = None

        try:
            # STEP 6: Create a new OTP record.
            otp_record = OTPVerification.objects.create(
                user=user,
                otp_hash=otp_hash,
                purpose="email_change",
                new_email=new_email,
                expires_at=expires_at,
                last_sent_at=now,
                attempt_count=0
            )

            # STEP 7: Send OTP to the NEW email address.
            send_email_change_otp(new_email, otp)

            # STEP 8: Invalidate previous unused email-change OTPs.
            OTPVerification.objects.filter(
                user=user,
                purpose="email_change",
                is_used=False
            ).exclude(
                id=otp_record.id
            ).update(
                is_used=True
            )

            return Response(
                {
                    "success": True,
                    "message": "Email verification OTP sent successfully.",
                    "otp_expiry_seconds": 300
                },
                status=status.HTTP_200_OK
            )

        except Exception:
            # Remove the newly created OTP if email delivery fails.
            if otp_record:
                otp_record.delete()

            return Response(
                {
                    "success": False,
                    "message": "Unable to send OTP. Please try again later."
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )


class VerifyEmailChangeOTPAPIView(APIView):
    permission_classes = [IsCustomerUser]
    throttle_scope = 'otp_verify'

    def post(self, request):

        serializer = VerifyEmailChangeOTPSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                {
                    "success": False,
                    "message": "OTP verification failed.",
                    "errors": serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        otp = serializer.validated_data['otp']

        with transaction.atomic():

            otp_record = OTPVerification.objects.select_for_update().filter(
                user=request.user,
                purpose='email_change',
                is_used=False,
                expires_at__gt=timezone.now()
            ).order_by('-created_at').first()

            if not otp_record:
                return Response(
                    {
                        "success": False,
                        "message": "Invalid or expired OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Check maximum failed attempts.
            if otp_record.attempt_count >= 5:
                otp_record.is_used = True
                otp_record.save(update_fields=['is_used'])

                return Response(
                    {
                        "success": False,
                        "message": "Maximum OTP attempts exceeded. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Check submitted OTP.
            if not check_password(otp, otp_record.otp_hash):

                record_failed_otp_attempt(otp_record)

                return Response(
                    {
                        "success": False,
                        "message": "Invalid or expired OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            new_email = otp_record.new_email

            # Check whether the email is already registered.
            if User.objects.filter(
                email__iexact=new_email
            ).exclude(pk=request.user.pk).exists():

                otp_record.is_used = True
                otp_record.save(update_fields=['is_used'])

                return Response(
                    {
                        "success": False,
                        "message": "This email address is already registered."
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Update customer email.
            request.user.email = new_email
            request.user.save(update_fields=['email'])

            # Mark OTP as used.
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])

        return Response(
            {
                "success": True,
                "message": "Email address updated successfully.",
                "user": {
                    "id": request.user.id,
                    "email": request.user.email
                }
            },
            status=status.HTTP_200_OK
        )


