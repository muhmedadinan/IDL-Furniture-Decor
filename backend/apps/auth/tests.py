import hashlib
import os
from datetime import timedelta
from io import BytesIO
import tempfile
from unittest.mock import patch

from cloudinary.exceptions import NotFound
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection, transaction
from django.db.models import QuerySet
from django.test import TestCase, TransactionTestCase
from django.test.utils import override_settings
from django.utils import timezone
from rest_framework_simplejwt.settings import api_settings
from PIL import Image
from rest_framework.response import Response
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from common.storage import CloudinaryImageStorage
from .models import OTPVerification, PasswordResetToken, User
from .permissions import IsAdminUser

LOCAL_TEST_STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}


class _AdminPermissionTestView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        return Response({"success": True})


class RolePermissionTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.customer = User.objects.create_user(
            username="permission-customer",
            email="permission-customer@example.com",
            password="CustomerPassword123!",
            is_active=True,
            role="customer",
        )
        self.admin = User.objects.create_user(
            username="permission-admin",
            email="permission-admin@example.com",
            password="AdminPassword123!",
            is_active=True,
            role="admin",
        )

    def get_admin_view_response(self, user=None):
        request = self.factory.get("/permission-test/")
        if user is not None:
            force_authenticate(request, user=user)
        return _AdminPermissionTestView.as_view()(request)

    def test_unauthenticated_request_is_rejected_from_admin_view(self):
        response = self.get_admin_view_response()

        self.assertEqual(response.status_code, 401)

    def test_customer_can_access_customer_profile(self):
        client = APIClient()
        client.force_authenticate(user=self.customer)

        response = client.get("/api/accounts/profile/")

        self.assertEqual(response.status_code, 200)

    def test_admin_is_denied_customer_profile(self):
        client = APIClient()
        client.force_authenticate(user=self.admin)

        response = client.get("/api/accounts/profile/")

        self.assertEqual(response.status_code, 403)

    def test_admin_can_access_admin_only_permission(self):
        response = self.get_admin_view_response(self.admin)

        self.assertEqual(response.status_code, 200)

    def test_customer_is_denied_admin_only_permission(self):
        response = self.get_admin_view_response(self.customer)

        self.assertEqual(response.status_code, 403)

    def test_blocked_customer_is_denied_customer_profile(self):
        self.customer.is_blocked = True
        self.customer.save(update_fields=["is_blocked"])
        client = APIClient()
        client.force_authenticate(user=self.customer)

        response = client.get("/api/accounts/profile/")

        self.assertEqual(response.status_code, 403)

    def test_blocked_admin_is_denied_admin_only_permission(self):
        self.admin.is_blocked = True
        self.admin.save(update_fields=["is_blocked"])

        response = self.get_admin_view_response(self.admin)

        self.assertEqual(response.status_code, 403)

    def test_inactive_users_are_denied(self):
        self.customer.is_active = False
        self.customer.save(update_fields=["is_active"])
        client = APIClient()
        client.force_authenticate(user=self.customer)

        customer_response = client.get("/api/accounts/profile/")

        self.admin.is_active = False
        self.admin.save(update_fields=["is_active"])
        admin_response = self.get_admin_view_response(self.admin)

        self.assertEqual(customer_response.status_code, 403)
        self.assertEqual(admin_response.status_code, 403)


class JWTStatusSecurityTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.customer = User.objects.create_user(
            username="jwt-customer",
            email="jwt-customer@example.com",
            password="CustomerPassword123!",
            is_active=True,
            role="customer",
        )
        self.admin = User.objects.create_user(
            username="jwt-admin",
            email="jwt-admin@example.com",
            password="AdminPassword123!",
            is_active=True,
            role="admin",
        )

    @staticmethod
    def issue_tokens(user):
        refresh = RefreshToken.for_user(user)
        return str(refresh), str(refresh.access_token)

    def get_admin_view_response(self, access_token):
        request = self.factory.get(
            "/permission-test/",
            HTTP_AUTHORIZATION=f"Bearer {access_token}",
        )
        return _AdminPermissionTestView.as_view()(request)

    def test_active_customer_access_token_can_use_customer_api(self):
        _, access_token = self.issue_tokens(self.customer)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        response = client.get("/api/accounts/profile/")

        self.assertEqual(response.status_code, 200)

    def test_active_admin_access_token_can_use_admin_permission(self):
        _, access_token = self.issue_tokens(self.admin)

        response = self.get_admin_view_response(access_token)

        self.assertEqual(response.status_code, 200)

    def test_customer_blocked_after_token_issue_loses_api_access(self):
        _, access_token = self.issue_tokens(self.customer)
        self.customer.is_blocked = True
        self.customer.save(update_fields=["is_blocked"])
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        response = client.get("/api/accounts/profile/")

        self.assertEqual(response.status_code, 403)

    def test_admin_blocked_after_token_issue_loses_api_access(self):
        _, access_token = self.issue_tokens(self.admin)
        self.admin.is_blocked = True
        self.admin.save(update_fields=["is_blocked"])

        response = self.get_admin_view_response(access_token)

        self.assertEqual(response.status_code, 403)

    def test_inactive_customer_access_token_is_rejected(self):
        _, access_token = self.issue_tokens(self.customer)
        self.customer.is_active = False
        self.customer.save(update_fields=["is_active"])
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        response = client.get("/api/accounts/profile/")

        self.assertEqual(response.status_code, 401)

    def test_blocked_customer_cannot_refresh_token(self):
        refresh_token, _ = self.issue_tokens(self.customer)
        self.customer.is_blocked = True
        self.customer.save(update_fields=["is_blocked"])

        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(response.status_code, 401)

    def test_invalid_refresh_token_is_rejected(self):
        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": "not-a-valid-refresh-token"},
            format="json",
        )
        self.assertEqual(response.status_code, 401)

    def test_expired_refresh_token_is_rejected(self):
        refresh = RefreshToken.for_user(self.customer)
        refresh.set_exp(lifetime=timedelta(seconds=-1))
        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": str(refresh)},
            format="json",
        )
        self.assertEqual(response.status_code, 401)

    def test_blocked_admin_cannot_refresh_token(self):
        refresh_token, _ = self.issue_tokens(self.admin)
        self.admin.is_blocked = True
        self.admin.save(update_fields=["is_blocked"])

        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(response.status_code, 401)

    def test_inactive_user_cannot_refresh_token(self):
        refresh_token, _ = self.issue_tokens(self.customer)
        self.customer.is_active = False
        self.customer.save(update_fields=["is_active"])

        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(response.status_code, 401)

    def test_active_customer_can_refresh_and_use_customer_api(self):
        refresh_token, _ = self.issue_tokens(self.customer)

        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["access"])
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
        profile_response = client.get("/api/accounts/profile/")
        self.assertEqual(profile_response.status_code, 200)

    def test_configured_access_and_refresh_lifetimes(self):
        refresh = RefreshToken.for_user(self.customer)
        access = refresh.access_token
        self.assertEqual(
            access['exp'] - access['iat'],
            int(api_settings.ACCESS_TOKEN_LIFETIME.total_seconds()),
        )
        self.assertEqual(
            refresh['exp'] - refresh['iat'],
            int(api_settings.REFRESH_TOKEN_LIFETIME.total_seconds()),
        )

    def test_refresh_rotation_returns_new_token_and_revokes_old_token(self):
        refresh_token, _ = self.issue_tokens(self.customer)

        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["access"])
        self.assertTrue(response.data["refresh"])
        self.assertNotEqual(response.data["refresh"], refresh_token)

        reuse_response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": refresh_token},
            format="json",
        )
        self.assertEqual(reuse_response.status_code, 401)

    def test_active_admin_can_refresh_and_use_admin_permission(self):
        refresh_token, _ = self.issue_tokens(self.admin)

        response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["access"])
        admin_response = self.get_admin_view_response(response.data["access"])
        self.assertEqual(admin_response.status_code, 200)

    def test_standard_token_obtain_cannot_bypass_role_or_status_policies(self):
        active_credentials = (
            (self.customer.email, "CustomerPassword123!"),
            (self.admin.email, "AdminPassword123!"),
        )

        for email, password in active_credentials:
            with self.subTest(email=email):
                response = APIClient().post(
                    "/api/token/",
                    {"email": email, "password": password},
                    format="json",
                )

                self.assertEqual(response.status_code, 403)
                self.assertFalse(response.data["success"])

        self.customer.is_blocked = True
        self.customer.save(update_fields=["is_blocked"])
        self.admin.is_active = False
        self.admin.save(update_fields=["is_active"])
        inactive_credentials = (
            (self.customer.email, "CustomerPassword123!"),
            (self.admin.email, "AdminPassword123!"),
        )

        for email, password in inactive_credentials:
            with self.subTest(email=email, status="blocked-or-inactive"):
                response = APIClient().post(
                    "/api/token/",
                    {"email": email, "password": password},
                    format="json",
                )

                self.assertEqual(response.status_code, 403)
                self.assertFalse(response.data["success"])


class AuthenticationThrottleTests(TestCase):
    def setUp(self):
        rate_overrides = patch.object(
            ScopedRateThrottle,
            "THROTTLE_RATES",
            {
                "customer_login": "1/minute",
                "admin_login": "1/minute",
                "registration": "1/minute",
                "otp_verify": "1/minute",
                "otp_resend": "1/minute",
                "forgot_password": "1/minute",
                "password_reset": "1/minute",
            },
        )
        rate_overrides.start()
        self.addCleanup(rate_overrides.stop)
        cache.clear()
        self.client = APIClient()
        self.customer = User.objects.create_user(
            username="throttle-customer",
            email="throttle-customer@example.com",
            password="CustomerPassword123!",
            is_active=True,
            role="customer",
        )
        self.admin = User.objects.create_user(
            username="throttle-admin",
            email="throttle-admin@example.com",
            password="AdminPassword123!",
            is_active=True,
            role="admin",
        )

    def tearDown(self):
        cache.clear()

    def assert_throttled_after_first_request(self, url, payload):
        first_response = self.client.post(url, payload, format="json")
        self.assertNotEqual(first_response.status_code, 429)

        throttled_response = self.client.post(url, payload, format="json")
        self.assertEqual(throttled_response.status_code, 429)
        self.assertFalse(throttled_response.data["success"])
        self.assertEqual(
            throttled_response.data["message"],
            "Request was throttled. Please try again later.",
        )
        self.assertGreaterEqual(
            throttled_response.data["retry_after_seconds"],
            1,
        )
        return first_response

    def test_customer_login_is_allowed_within_limit_and_throttled_afterward(self):
        response = self.assert_throttled_after_first_request(
            "/api/accounts/login/",
            {"email": self.customer.email, "password": "CustomerPassword123!"},
        )

        self.assertEqual(response.status_code, 200)

    def test_admin_login_is_allowed_within_limit_and_throttled_afterward(self):
        response = self.assert_throttled_after_first_request(
            "/api/admin/auth/login/",
            {"email": self.admin.email, "password": "AdminPassword123!"},
        )

        self.assertEqual(response.status_code, 200)

    @patch("apps.auth.views.send_registration_otp")
    def test_registration_is_allowed_within_limit_and_throttled_afterward(self, send_otp):
        send_otp.return_value = 1
        response = self.assert_throttled_after_first_request(
            "/api/accounts/register/",
            {
                "full_name": "Throttle Customer",
                "email": "throttle-register@example.com",
                "password": "StrongPassphrase928!",
                "confirm_password": "StrongPassphrase928!",
                "accept_terms": True,
            },
        )

        self.assertEqual(response.status_code, 201)

    def test_otp_verification_is_throttled(self):
        response = self.assert_throttled_after_first_request(
            "/api/accounts/verify-otp/",
            {"email": "missing-otp@example.com", "otp": "123456"},
        )

        self.assertEqual(response.status_code, 400)

    def test_password_reset_otp_verification_is_throttled(self):
        response = self.assert_throttled_after_first_request(
            "/api/accounts/verify-reset-otp/",
            {"email": "missing-reset@example.com", "otp": "123456"},
        )

        self.assertEqual(response.status_code, 400)

    @patch("apps.auth.views.send_registration_otp")
    def test_otp_resend_is_throttled(self, send_otp):
        send_otp.return_value = 1
        user = User.objects.create_user(
            username="throttle-resend",
            email="throttle-resend@example.com",
            password="CustomerPassword123!",
            is_active=False,
            role="customer",
        )
        response = self.assert_throttled_after_first_request(
            "/api/accounts/resend-otp/",
            {"email": user.email},
        )

        self.assertEqual(response.status_code, 200)

    def test_forgot_password_is_throttled(self):
        response = self.assert_throttled_after_first_request(
            "/api/accounts/forgot-password/",
            {"email": "unknown-forgot@example.com"},
        )

        self.assertEqual(response.status_code, 200)

    def test_password_reset_is_allowed_within_limit_and_throttled_afterward(self):
        reset_token = "known-reset-token-for-test"
        PasswordResetToken.objects.create(
            user=self.customer,
            token_hash=make_password(reset_token),
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        response = self.assert_throttled_after_first_request(
            "/api/accounts/reset-password/",
            {
                "email": self.customer.email,
                "reset_token": reset_token,
                "new_password": "AnotherStrongPassphrase942!",
                "confirm_password": "AnotherStrongPassphrase942!",
            },
        )

        self.assertEqual(response.status_code, 200)

    @patch("apps.auth.views.send_registration_otp")
    def test_existing_resend_cooldown_is_still_enforced_across_ips(self, send_otp):
        send_otp.return_value = 1
        user = User.objects.create_user(
            username="cooldown-customer",
            email="cooldown-customer@example.com",
            password="CustomerPassword123!",
            is_active=False,
            role="customer",
        )
        first_client = APIClient(REMOTE_ADDR="198.51.100.10")
        first_response = first_client.post(
            "/api/accounts/resend-otp/",
            {"email": user.email},
            format="json",
        )
        second_client = APIClient(REMOTE_ADDR="198.51.100.11")
        second_response = second_client.post(
            "/api/accounts/resend-otp/",
            {"email": user.email},
            format="json",
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 429)
        self.assertIn("Please wait", second_response.data["message"])

    def test_existing_resend_window_limit_is_still_enforced(self):
        user = User.objects.create_user(
            username="window-limit-customer",
            email="window-limit@example.com",
            password="CustomerPassword123!",
            is_active=False,
            role="customer",
        )
        for _ in range(3):
            OTPVerification.objects.create(
                user=user,
                otp_hash=hashlib.sha256(b"123456").hexdigest(),
                purpose="registration",
                expires_at=timezone.now() + timedelta(minutes=5),
            )

        response = self.client.post(
            "/api/accounts/resend-otp/",
            {"email": user.email},
            format="json",
        )

        self.assertEqual(response.status_code, 429)
        self.assertIn("Maximum OTP requests", response.data["message"])

    def test_existing_otp_attempt_limit_is_still_enforced(self):
        user = User.objects.create_user(
            username="attempt-limit-customer",
            email="attempt-limit@example.com",
            password="CustomerPassword123!",
            is_active=False,
            role="customer",
        )
        OTPVerification.objects.create(
            user=user,
            otp_hash=hashlib.sha256(b"123456").hexdigest(),
            purpose="registration",
            expires_at=timezone.now() + timedelta(minutes=5),
        )

        for attempt in range(5):
            client = APIClient(REMOTE_ADDR=f"203.0.113.{attempt + 1}")
            response = client.post(
                "/api/accounts/verify-otp/",
                {"email": user.email, "otp": "000000"},
                format="json",
            )
            self.assertEqual(response.status_code, 400)

        otp_record = OTPVerification.objects.get(user=user, purpose="registration")
        self.assertEqual(otp_record.attempt_count, 5)
        self.assertTrue(otp_record.is_used)


class AdminLoginAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = "/api/admin/auth/login/"
        self.admin = User.objects.create_user(
            username="admin-login-user",
            email="admin-login@example.com",
            password="AdminPassword123!",
            first_name="Store",
            last_name="Admin",
            is_active=True,
            role="admin",
        )

    def test_active_unblocked_admin_receives_jwt_tokens(self):
        response = self.client.post(
            self.url,
            {"email": self.admin.email.upper(), "password": "AdminPassword123!"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["message"], "Login successful.")
        self.assertTrue(response.data["tokens"]["access"])
        self.assertTrue(response.data["tokens"]["refresh"])
        self.assertEqual(response.data["user"]["id"], self.admin.id)
        self.assertEqual(response.data["user"]["role"], "admin")
        self.assertNotIn("password", response.data["user"])

    def test_customer_account_is_rejected_with_generic_authentication_error(self):
        customer = User.objects.create_user(
            username="admin-login-customer",
            email="admin-login-customer@example.com",
            password="CustomerPassword123!",
            is_active=True,
            role="customer",
        )

        response = self.client.post(
            self.url,
            {"email": customer.email, "password": "CustomerPassword123!"},
            format="json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["message"], "Invalid email or password.")

    def test_invalid_credentials_are_rejected_with_generic_error(self):
        response = self.client.post(
            self.url,
            {"email": self.admin.email, "password": "WrongPassword123!"},
            format="json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["message"], "Invalid email or password.")

    def test_blocked_admin_is_rejected_with_generic_authentication_error(self):
        self.admin.is_blocked = True
        self.admin.save(update_fields=["is_blocked"])

        response = self.client.post(
            self.url,
            {"email": self.admin.email, "password": "AdminPassword123!"},
            format="json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["message"], "Invalid email or password.")

    def test_inactive_admin_is_rejected_with_generic_authentication_error(self):
        self.admin.is_active = False
        self.admin.save(update_fields=["is_active"])

        response = self.client.post(
            self.url,
            {"email": self.admin.email, "password": "AdminPassword123!"},
            format="json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["message"], "Invalid email or password.")


class PasswordResetWorkflowTests(TestCase):
    @patch("apps.auth.views.send_password_reset_otp")
    def test_password_reset_otp_and_token_complete_workflow(self, send_otp):
        user = User.objects.create_user(
            username="reset-customer",
            email="reset@example.com",
            password="InitialPassword123!",
            is_active=True,
            role="customer",
        )
        send_otp.return_value = 1
        client = APIClient()

        request_response = client.post(
            "/api/accounts/forgot-password/",
            {"email": user.email},
            format="json",
        )

        self.assertEqual(request_response.status_code, 200)
        self.assertTrue(request_response.data["success"])
        send_otp.assert_called_once()
        otp = send_otp.call_args.args[1]

        verify_response = client.post(
            "/api/accounts/verify-reset-otp/",
            {"email": user.email, "otp": otp},
            format="json",
        )

        self.assertEqual(verify_response.status_code, 200)
        reset_token = verify_response.data["reset_token"]

        reset_response = client.post(
            "/api/accounts/reset-password/",
            {
                "email": user.email,
                "reset_token": reset_token,
                "new_password": "AbrandnewPassphrase902!",
                "confirm_password": "AbrandnewPassphrase902!",
            },
            format="json",
        )

        self.assertEqual(reset_response.status_code, 200)
        self.assertTrue(reset_response.data["success"])
        user.refresh_from_db()
        self.assertTrue(user.check_password("AbrandnewPassphrase902!"))

        old_password_response = client.post(
            "/api/accounts/login/",
            {"email": user.email, "password": "InitialPassword123!"},
            format="json",
        )
        new_password_response = client.post(
            "/api/accounts/login/",
            {"email": user.email, "password": "AbrandnewPassphrase902!"},
            format="json",
        )
        self.assertEqual(old_password_response.status_code, 401)
        self.assertEqual(new_password_response.status_code, 200)

    @patch("apps.auth.views.send_password_reset_otp")
    def test_wrong_password_reset_otp_is_rejected(self, send_otp):
        user = User.objects.create_user(
            username="wrong-otp-customer",
            email="wrong-otp@example.com",
            password="InitialPassword123!",
            is_active=True,
            role="customer",
        )
        send_otp.return_value = 1
        client = APIClient()
        client.post(
            "/api/accounts/forgot-password/",
            {"email": user.email},
            format="json",
        )
        actual_otp = send_otp.call_args.args[1]
        wrong_otp = f"{(int(actual_otp) + 1) % 1000000:06d}"

        response = client.post(
            "/api/accounts/verify-reset-otp/",
            {"email": user.email, "otp": wrong_otp},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["message"], "Invalid or expired OTP.")


class RegistrationOTPWorkflowTests(TestCase):
    @patch("apps.auth.views.send_registration_otp")
    def test_successful_registration_otp_cannot_be_reused(self, send_otp):
        send_otp.return_value = 1
        client = APIClient()
        registration_response = client.post(
            "/api/accounts/register/",
            {
                "full_name": "Test Customer",
                "email": "register@example.com",
                "password": "StrongPassphrase928!",
                "confirm_password": "StrongPassphrase928!",
                "accept_terms": True,
            },
            format="json",
        )

        self.assertEqual(registration_response.status_code, 201)
        otp = send_otp.call_args.args[1]
        payload = {"email": "register@example.com", "otp": otp}

        first_verification = client.post(
            "/api/accounts/verify-otp/",
            payload,
            format="json",
        )
        duplicate_verification = client.post(
            "/api/accounts/verify-otp/",
            payload,
            format="json",
        )

        self.assertEqual(first_verification.status_code, 200)
        self.assertTrue(first_verification.data["success"])
        self.assertEqual(duplicate_verification.status_code, 400)


class ProfileImageWorkflowTests(TestCase):
    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(self.media_directory.cleanup)
        self.addCleanup(media_override.disable)

        self.user = User.objects.create_user(
            username="profile-image-customer",
            email="profile-image@example.com",
            password="InitialPassword123!",
            is_active=True,
            role="customer",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    @staticmethod
    def make_image(name="avatar.jpg"):
        image_data = BytesIO()
        Image.new("RGB", (120, 120), color="navy").save(image_data, format="JPEG")
        return SimpleUploadedFile(
            name,
            image_data.getvalue(),
            content_type="image/jpeg",
        )

    def test_upload_replace_profile_image_and_delete(self):
        profile_response = self.client.get("/api/accounts/profile/")
        self.assertEqual(profile_response.status_code, 200)
        self.assertIsNone(profile_response.data["user"]["profile_image"])

        invalid_response = self.client.post(
            "/api/accounts/profile/image/",
            {"profile_image": SimpleUploadedFile("bad.txt", b"not an image", content_type="text/plain")},
            format="multipart",
        )
        self.assertEqual(invalid_response.status_code, 400)

        oversized_response = self.client.post(
            "/api/accounts/profile/image/",
            {"profile_image": SimpleUploadedFile("large.jpg", b"x" * (5 * 1024 * 1024 + 1), content_type="image/jpeg")},
            format="multipart",
        )
        self.assertEqual(oversized_response.status_code, 400)

        first_upload = self.client.post(
            "/api/accounts/profile/image/",
            {"profile_image": self.make_image("first.jpg")},
            format="multipart",
        )
        self.assertEqual(first_upload.status_code, 200)
        stored_user = User.objects.get(pk=self.user.pk)
        first_image_name = stored_user.profile_image.name
        storage = stored_user.profile_image.storage
        self.assertTrue(storage.exists(first_image_name))

        profile_response = self.client.get("/api/accounts/profile/")
        self.assertEqual(
            profile_response.data["user"]["profile_image"],
            first_upload.data["profile_image"],
        )

        with self.captureOnCommitCallbacks(execute=True):
            second_upload = self.client.post(
                "/api/accounts/profile/image/",
                {"profile_image": self.make_image("second.jpg")},
                format="multipart",
            )
        self.assertEqual(second_upload.status_code, 200)
        self.assertFalse(storage.exists(first_image_name))

        stored_user.refresh_from_db()
        current_image_name = stored_user.profile_image.name
        with self.captureOnCommitCallbacks(execute=True):
            delete_response = self.client.delete("/api/accounts/profile/image/")
        self.assertEqual(delete_response.status_code, 200)
        self.assertIsNone(delete_response.data["profile_image"])
        self.assertFalse(storage.exists(current_image_name))

        missing_image_response = self.client.delete("/api/accounts/profile/image/")
        self.assertEqual(missing_image_response.status_code, 404)

    def test_missing_and_null_profile_image_return_400(self):
        missing_response = self.client.post(
            "/api/accounts/profile/image/",
            {},
            format="multipart",
        )
        self.assertEqual(missing_response.status_code, 400)
        self.assertFalse(missing_response.data["success"])
        self.assertIn("profile_image", missing_response.data["errors"])

        null_response = self.client.post(
            "/api/accounts/profile/image/",
            {"profile_image": None},
            format="json",
        )
        self.assertEqual(null_response.status_code, 400)
        self.assertFalse(null_response.data["success"])
        self.assertIn("profile_image", null_response.data["errors"])

    def test_profile_image_endpoints_require_authentication(self):
        anonymous_client = APIClient()
        upload_response = anonymous_client.post(
            "/api/accounts/profile/image/",
            {"profile_image": self.make_image()},
            format="multipart",
        )
        delete_response = anonymous_client.delete("/api/accounts/profile/image/")
        self.assertEqual(upload_response.status_code, 401)
        self.assertEqual(delete_response.status_code, 401)

    @patch("apps.auth.views.send_email_change_otp")
    def test_email_change_otp_updates_only_authenticated_users_email(self, send_otp):
        user = User.objects.create_user(
            username="email-change-customer",
            email="before@example.com",
            password="InitialPassword123!",
            is_active=True,
            role="customer",
        )
        User.objects.create_user(
            username="existing-customer",
            email="taken@example.com",
            password="InitialPassword123!",
            is_active=True,
            role="customer",
        )

        unauthenticated_response = APIClient().post(
            "/api/accounts/change-email/",
            {"new_email": "after@example.com"},
            format="json",
        )
        self.assertEqual(unauthenticated_response.status_code, 401)

        client = APIClient()
        client.force_authenticate(user=user)
        duplicate_response = client.post(
            "/api/accounts/change-email/",
            {"new_email": "taken@example.com"},
            format="json",
        )
        self.assertEqual(duplicate_response.status_code, 400)

        request_response = client.post(
            "/api/accounts/change-email/",
            {"new_email": "after@example.com"},
            format="json",
        )
        self.assertEqual(request_response.status_code, 200)
        otp = send_otp.call_args.args[1]

        wrong_otp = f"{(int(otp) + 1) % 1000000:06d}"
        invalid_verification = client.post(
            "/api/accounts/verify-email-change/",
            {"otp": wrong_otp},
            format="json",
        )
        self.assertEqual(invalid_verification.status_code, 400)

        verify_response = client.post(
            "/api/accounts/verify-email-change/",
            {"otp": otp},
            format="json",
        )
        self.assertEqual(verify_response.status_code, 200)
        self.assertEqual(verify_response.data["user"]["email"], "after@example.com")
        user.refresh_from_db()
        self.assertEqual(user.email, "after@example.com")

    def test_change_password_requires_authentication_and_new_password_works(self):
        user = User.objects.create_user(
            username="password-change-customer",
            email="password-change@example.com",
            password="InitialPassword123!",
            is_active=True,
            role="customer",
        )
        payload = {
            "old_password": "InitialPassword123!",
            "new_password": "XylophoneCove74!Q",
            "confirm_password": "XylophoneCove74!Q",
        }

        unauthenticated_response = APIClient().post(
            "/api/accounts/change-password/",
            payload,
            format="json",
        )
        self.assertEqual(unauthenticated_response.status_code, 401)

        client = APIClient()
        client.force_authenticate(user=user)
        wrong_current_password = client.post(
            "/api/accounts/change-password/",
            {**payload, "old_password": "IncorrectCurrentPass1!"},
            format="json",
        )
        weak_password = client.post(
            "/api/accounts/change-password/",
            {**payload, "new_password": "short", "confirm_password": "short"},
            format="json",
        )
        mismatched_password = client.post(
            "/api/accounts/change-password/",
            {**payload, "confirm_password": "DifferentPassphrase99!"},
            format="json",
        )
        self.assertEqual(wrong_current_password.status_code, 400)
        self.assertEqual(weak_password.status_code, 400)
        self.assertEqual(mismatched_password.status_code, 400)

        response = client.post(
            "/api/accounts/change-password/",
            payload,
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(user.check_password(payload["new_password"]))

        client.force_authenticate(user=None)
        old_password_response = client.post(
            "/api/accounts/login/",
            {"email": user.email, "password": "InitialPassword123!"},
            format="json",
        )
        login_response = client.post(
            "/api/accounts/login/",
            {"email": user.email, "password": payload["new_password"]},
            format="json",
        )
        self.assertEqual(old_password_response.status_code, 401)
        self.assertEqual(login_response.status_code, 200)


class CloudinaryProfileImageWorkflowTests(TestCase):
    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(MEDIA_ROOT=self.media_directory.name)
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.environment = patch.dict(os.environ, {
            'CLOUDINARY_CLOUD_NAME': 'test-cloud',
            'CLOUDINARY_API_KEY': 'test-key',
            'CLOUDINARY_API_SECRET': 'test-secret',
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)

        self.remote_assets = {}
        resource_patcher = patch(
            'common.storage.cloudinary.api.resource',
            side_effect=self.get_remote_asset,
        )
        upload_patcher = patch(
            'common.storage.cloudinary.uploader.upload',
            side_effect=self.upload_remote_asset,
        )
        destroy_patcher = patch(
            'common.storage.cloudinary.uploader.destroy',
            side_effect=self.delete_remote_asset,
        )
        self.resource_mock = resource_patcher.start()
        self.upload_mock = upload_patcher.start()
        self.destroy_mock = destroy_patcher.start()
        self.addCleanup(resource_patcher.stop)
        self.addCleanup(upload_patcher.stop)
        self.addCleanup(destroy_patcher.stop)

        self.user = User.objects.create_user(
            username='cloud-profile-customer',
            email='cloud-profile@example.com',
            password='InitialPassword123!',
            is_active=True,
            role='customer',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def get_remote_asset(self, public_id, **kwargs):
        if public_id not in self.remote_assets:
            raise NotFound('not found')
        return {
            'public_id': public_id,
            'resource_type': 'image',
            'bytes': 1,
        }

    def upload_remote_asset(self, file, folder, public_id, **kwargs):
        complete_public_id = f'{folder}/{public_id}'
        self.remote_assets[complete_public_id] = True
        return {
            'public_id': complete_public_id,
            'resource_type': 'image',
            'secure_url': 'https://res.cloudinary.com/test-cloud/image/upload/test.jpg',
        }

    def delete_remote_asset(self, public_id, **kwargs):
        self.remote_assets.pop(public_id, None)
        return {'result': 'ok'}

    def test_upload_replacement_and_remove_target_the_correct_cloud_assets(self):
        first = self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        storage = self.user.profile_image.storage
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]
        self.assertEqual(self.upload_mock.call_count, 1)
        self.assertIn(first_public_id, self.remote_assets)
        self.assertTrue(storage.exists(first_name))

        with self.captureOnCommitCallbacks(execute=True):
            second = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
                format='multipart',
            )
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(self.upload_mock.call_count, 2)
        self.user.refresh_from_db()
        second_name = self.user.profile_image.name
        second_public_id = CloudinaryImageStorage()._asset(second_name)[3]

        self.assertNotEqual(first_name, second_name)
        self.assertNotIn(first_public_id, self.remote_assets)
        self.assertIn(second_public_id, self.remote_assets)
        self.assertEqual(
            self.destroy_mock.call_args_list[0].args[0],
            first_public_id,
        )
        self.assertEqual(
            self.destroy_mock.call_count,
            1,
            'Replacing the image must not delete the newly uploaded image.',
        )

        with self.captureOnCommitCallbacks(execute=True):
            removed = self.client.delete('/api/accounts/profile/image/')
        self.assertEqual(removed.status_code, 200, removed.data)
        self.assertNotIn(second_public_id, self.remote_assets)
        self.assertEqual(self.destroy_mock.call_args_list[1].args[0], second_public_id)
        self.assertEqual(
            sum(len(files) for _, _, files in os.walk(self.media_directory.name)),
            0,
        )

    def test_replace_defers_old_image_deletion_until_commit(self):
        first = self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            second = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
                format='multipart',
            )
        self.assertEqual(second.status_code, 200, second.data)
        self.assertIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()
        self.assertEqual(len(callbacks), 1)

        callbacks[0]()
        self.assertNotIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_called_once()

    def test_delete_defers_old_image_deletion_until_commit(self):
        first = self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            removed = self.client.delete('/api/accounts/profile/image/')
        self.assertEqual(removed.status_code, 200, removed.data)
        self.assertIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()
        self.assertEqual(len(callbacks), 1)

        callbacks[0]()
        self.assertNotIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_called_once()

    def test_rollback_preserves_old_image(self):
        self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]

        with self.captureOnCommitCallbacks(execute=True):
            with transaction.atomic():
                response = self.client.post(
                    '/api/accounts/profile/image/',
                    {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
                    format='multipart',
                )
                self.assertEqual(response.status_code, 200, response.data)
                transaction.set_rollback(True)

        self.user.refresh_from_db()
        self.assertEqual(self.user.profile_image.name, first_name)
        self.assertIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()

    def test_db_save_failure_cleans_only_new_image_and_preserves_old(self):
        self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]
        uploaded_ids = []
        original_upload = self.upload_remote_asset

        def track_upload(file, folder, public_id, **kwargs):
            result = original_upload(file, folder, public_id, **kwargs)
            uploaded_ids.append(result['public_id'])
            return result

        self.upload_mock.side_effect = track_upload
        with (
            patch.object(User, 'save', side_effect=DatabaseError('db-secret-detail')),
            self.captureOnCommitCallbacks(execute=True),
        ):
            with self.assertRaises(DatabaseError):
                self.client.post(
                    '/api/accounts/profile/image/',
                    {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
                    format='multipart',
                )

        self.assertEqual(len(uploaded_ids), 1)
        new_public_id = uploaded_ids[0]
        self.user.refresh_from_db()
        self.assertEqual(self.user.profile_image.name, first_name)
        self.assertIn(first_public_id, self.remote_assets)
        self.assertNotIn(new_public_id, self.remote_assets)
        self.destroy_mock.assert_called_once()
        self.assertEqual(self.destroy_mock.call_args.args[0], new_public_id)

    def test_new_image_cleanup_failure_logs_sanitized_and_preserves_db_error(self):
        self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        uploaded_names = []
        original_save = CloudinaryImageStorage.save

        def track_save(storage_self, name, content):
            saved = original_save(storage_self, name, content)
            uploaded_names.append(saved)
            return saved

        with (
            patch.object(CloudinaryImageStorage, 'save', autospec=True, side_effect=track_save),
            patch.object(User, 'save', side_effect=DatabaseError('db-secret-detail')),
            patch.object(CloudinaryImageStorage, 'delete', side_effect=RuntimeError('sdk-secret-detail')),
            self.assertLogs('apps.profile.views', level='WARNING') as logs,
        ):
            with self.assertRaises(DatabaseError):
                self.client.post(
                    '/api/accounts/profile/image/',
                    {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
                    format='multipart',
                )

        self.assertEqual(len(uploaded_names), 1)
        expected_label = hashlib.sha256(uploaded_names[0].encode('utf-8')).hexdigest()[:12]
        combined = ' '.join(logs.output)
        self.assertIn(expected_label, combined)
        self.assertIn('RuntimeError', combined)
        self.assertNotIn('sdk-secret-detail', combined)
        self.assertNotIn(uploaded_names[0], combined)
        self.user.refresh_from_db()
        self.assertEqual(self.user.profile_image.name, first_name)

    def test_old_image_delete_failure_preserves_200_and_logs_sanitized(self):
        self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]
        expected_first_label = hashlib.sha256(first_name.encode('utf-8')).hexdigest()[:12]

        with (
            patch.object(CloudinaryImageStorage, 'delete', side_effect=RuntimeError('cloud-secret-detail')),
            self.assertLogs('apps.profile.views', level='WARNING') as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            replaced = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
                format='multipart',
            )

        self.assertEqual(replaced.status_code, 200, replaced.data)
        self.assertTrue(replaced.data['success'])
        self.user.refresh_from_db()
        second_name = self.user.profile_image.name
        self.assertNotEqual(second_name, first_name)
        combined = ' '.join(logs.output)
        self.assertIn(expected_first_label, combined)
        self.assertIn('RuntimeError', combined)
        self.assertNotIn('cloud-secret-detail', combined)
        self.assertNotIn(first_public_id, combined)
        self.assertNotIn(first_name, combined)

        expected_second_label = hashlib.sha256(second_name.encode('utf-8')).hexdigest()[:12]
        with (
            patch.object(CloudinaryImageStorage, 'delete', side_effect=RuntimeError('delete-secret-detail')),
            self.assertLogs('apps.profile.views', level='WARNING') as del_logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            removed = self.client.delete('/api/accounts/profile/image/')

        self.assertEqual(removed.status_code, 200, removed.data)
        self.assertIsNone(removed.data['profile_image'])
        del_combined = ' '.join(del_logs.output)
        self.assertIn(expected_second_label, del_combined)
        self.assertIn('RuntimeError', del_combined)
        self.assertNotIn('delete-secret-detail', del_combined)
        self.assertNotIn(second_name, del_combined)

    def test_remaining_user_reference_prevents_old_image_deletion(self):
        self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('shared.jpg')},
            format='multipart',
        )
        self.user.refresh_from_db()
        shared_name = self.user.profile_image.name
        shared_public_id = CloudinaryImageStorage()._asset(shared_name)[3]

        other_user = User.objects.create_user(
            username='other-shared-customer',
            email='other-shared@example.com',
            password='InitialPassword123!',
            is_active=True,
            role='customer',
        )
        other_user.profile_image.name = shared_name
        other_user.profile_image._committed = True
        other_user.save(update_fields=['profile_image'])

        with self.captureOnCommitCallbacks(execute=True):
            replaced = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('replacement.jpg')},
                format='multipart',
            )

        self.assertEqual(replaced.status_code, 200, replaced.data)
        self.assertIn(shared_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()

    def test_same_old_and_new_asset_is_not_deleted(self):
        self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]

        with (
            patch.object(CloudinaryImageStorage, 'save', return_value=first_name),
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('same.jpg')},
                format='multipart',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()

        with (
            patch.object(CloudinaryImageStorage, 'save', return_value=first_name),
            patch.object(User, 'save', side_effect=DatabaseError('db-fail')),
            self.captureOnCommitCallbacks(execute=True),
        ):
            with self.assertRaises(DatabaseError):
                self.client.post(
                    '/api/accounts/profile/image/',
                    {'profile_image': ProfileImageWorkflowTests.make_image('same-fail.jpg')},
                    format='multipart',
                )

        self.assertIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()

    def test_rollback_cleanup_skips_when_saved_name_referenced_by_another_user(self):
        other_user = User.objects.create_user(
            username='other-rollback-customer',
            email='other-rollback@example.com',
            password='InitialPassword123!',
            is_active=True,
            role='customer',
        )
        shared_name = 'profile_images/profile_shared_other_user.jpg'
        shared_public_id = CloudinaryImageStorage()._asset(shared_name)[3]
        self.remote_assets[shared_public_id] = True
        other_user.profile_image.name = shared_name
        other_user.profile_image._committed = True
        other_user.save(update_fields=['profile_image'])

        with (
            patch.object(CloudinaryImageStorage, 'save', return_value=shared_name),
            patch.object(User, 'save', side_effect=DatabaseError('db-secret-detail')),
        ):
            with self.assertRaisesMessage(DatabaseError, 'db-secret-detail'):
                self.client.post(
                    '/api/accounts/profile/image/',
                    {'profile_image': ProfileImageWorkflowTests.make_image('collide.jpg')},
                    format='multipart',
                )

        self.assertIn(shared_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()

    def test_rollback_cleanup_fails_closed_when_reference_check_errors(self):
        uploaded_names = []
        original_save = CloudinaryImageStorage.save
        original_exists = QuerySet.exists

        def track_save(storage_self, name, content):
            saved = original_save(storage_self, name, content)
            uploaded_names.append(saved)
            return saved

        def fail_profile_exists(qs_self):
            if 'profile_image' in str(qs_self.query):
                raise DatabaseError('ref-check-secret-detail')
            return original_exists(qs_self)

        with (
            patch.object(CloudinaryImageStorage, 'save', autospec=True, side_effect=track_save),
            patch.object(User, 'save', side_effect=DatabaseError('db-original-error')),
            patch.object(QuerySet, 'exists', autospec=True, side_effect=fail_profile_exists),
            self.assertLogs('apps.profile.views', level='WARNING') as logs,
        ):
            with self.assertRaisesMessage(DatabaseError, 'db-original-error'):
                self.client.post(
                    '/api/accounts/profile/image/',
                    {'profile_image': ProfileImageWorkflowTests.make_image('rollback-check.jpg')},
                    format='multipart',
                )

        self.assertEqual(len(uploaded_names), 1)
        expected_label = hashlib.sha256(uploaded_names[0].encode('utf-8')).hexdigest()[:12]
        self.destroy_mock.assert_not_called()
        combined = ' '.join(logs.output)
        self.assertIn(expected_label, combined)
        self.assertIn('DatabaseError', combined)
        self.assertNotIn('ref-check-secret-detail', combined)
        self.assertNotIn(uploaded_names[0], combined)

    def test_on_commit_reference_check_failure_skips_deletion_and_logs_sanitized(self):
        self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]
        expected_label = hashlib.sha256(first_name.encode('utf-8')).hexdigest()[:12]

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            replaced = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
                format='multipart',
            )
        self.assertEqual(replaced.status_code, 200, replaced.data)
        self.assertEqual(len(callbacks), 1)

        with (
            patch.object(QuerySet, 'exists', side_effect=DatabaseError('on-commit-check-secret')),
            self.assertLogs('apps.profile.views', level='WARNING') as logs,
        ):
            callbacks[0]()

        self.assertIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()
        combined = ' '.join(logs.output)
        self.assertIn(expected_label, combined)
        self.assertIn('DatabaseError', combined)
        self.assertNotIn('on-commit-check-secret', combined)
        self.assertNotIn(first_public_id, combined)
        self.assertNotIn(first_name, combined)


class ProfileImageLifecycleTransactionTests(TransactionTestCase):
    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_directory.cleanup)
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)

        self.user = User.objects.create_user(
            username='tx-profile-customer',
            email='tx-profile@example.com',
            password='InitialPassword123!',
            first_name='Before',
            last_name='Name',
            is_active=True,
            role='customer',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_upload_runs_outside_atomic_block_and_preserves_unrelated_field_edits(self):
        storage = User._meta.get_field('profile_image').storage
        original_save = FileSystemStorage.save
        atomic_states = []

        def inspect_and_save(storage_self, name, content):
            atomic_states.append(connection.in_atomic_block)
            # Simulate an unrelated profile edit committed before the lock is taken.
            User.objects.filter(pk=self.user.pk).update(
                first_name='UpdatedFirst',
                last_name='UpdatedLast',
            )
            return original_save(storage_self, name, content)

        with patch.object(FileSystemStorage, 'save', autospec=True, side_effect=inspect_and_save):
            response = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
                format='multipart',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(atomic_states, [False])
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'UpdatedFirst')
        self.assertEqual(self.user.last_name, 'UpdatedLast')
        self.assertTrue(storage.exists(self.user.profile_image.name))

    def test_sequential_post_post_and_post_delete_leave_no_orphans(self):
        storage = User._meta.get_field('profile_image').storage

        first = self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.user.refresh_from_db()
        first_name = self.user.profile_image.name

        second = self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('second.jpg')},
            format='multipart',
        )
        self.assertEqual(second.status_code, 200, second.data)
        self.user.refresh_from_db()
        second_name = self.user.profile_image.name
        self.assertFalse(storage.exists(first_name))
        self.assertTrue(storage.exists(second_name))

        # Third POST interleaved right before a DELETE via locked read.
        third = self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('third.jpg')},
            format='multipart',
        )
        self.assertEqual(third.status_code, 200, third.data)
        self.user.refresh_from_db()
        third_name = self.user.profile_image.name
        self.assertFalse(storage.exists(second_name))
        self.assertTrue(storage.exists(third_name))

        removed = self.client.delete('/api/accounts/profile/image/')
        self.assertEqual(removed.status_code, 200, removed.data)
        self.assertFalse(storage.exists(third_name))
        remaining_files = [
            name
            for _, _, files in os.walk(self.media_directory.name)
            for name in files
        ]
        self.assertEqual(remaining_files, [])

    def test_concurrent_replacement_uses_locked_db_value_over_stale_request_user(self):
        storage = User._meta.get_field('profile_image').storage

        first = self.client.post(
            '/api/accounts/profile/image/',
            {'profile_image': ProfileImageWorkflowTests.make_image('first.jpg')},
            format='multipart',
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.user.refresh_from_db()
        stale_first_name = self.user.profile_image.name
        # Keep self.user holding stale_first_name while DB moves to interleaved_name.
        interleaved_name = storage.save(
            'profile_images/profile_interleaved_latest.jpg',
            ProfileImageWorkflowTests.make_image('interleaved.jpg'),
        )
        original_save = FileSystemStorage.save

        def simulate_concurrent_update(storage_self, name, content):
            User.objects.filter(pk=self.user.pk).update(profile_image=interleaved_name)
            return original_save(storage_self, name, content)

        with patch.object(FileSystemStorage, 'save', autospec=True, side_effect=simulate_concurrent_update):
            latest = self.client.post(
                '/api/accounts/profile/image/',
                {'profile_image': ProfileImageWorkflowTests.make_image('latest.jpg')},
                format='multipart',
            )

        self.assertEqual(latest.status_code, 200, latest.data)
        self.user.refresh_from_db()
        latest_name = self.user.profile_image.name
        self.assertNotEqual(latest_name, interleaved_name)
        self.assertNotEqual(latest_name, stale_first_name)
        # Locked read must clean up the latest committed DB value, not the stale one.
        self.assertFalse(storage.exists(interleaved_name))
        self.assertTrue(storage.exists(stale_first_name))
        self.assertTrue(storage.exists(latest_name))


class AdminCustomerManagementAPITests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="customer-api-admin",
            email="customer-api-admin@example.com",
            password="AdminPassword123!",
            role="admin",
            is_active=True,
        )
        self.customer = User.objects.create_user(
            username="managed-customer",
            email="managed-customer@example.com",
            password="CustomerPassword123!",
            first_name="Alice",
            last_name="Smith",
            role="customer",
            is_active=True,
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(user=self.customer)
        self.list_url = "/api/admin/customers/"

    def test_unauthenticated_requests_are_denied(self):
        response = APIClient().get(self.list_url)

        self.assertEqual(response.status_code, 401)

    def test_customer_cannot_access_admin_customer_apis(self):
        response = self.customer_client.get(self.list_url)

        self.assertEqual(response.status_code, 403)

    def test_admin_can_list_customers_without_sensitive_fields(self):
        response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["count"], 1)
        customer_data = response.data["customers"][0]
        self.assertEqual(customer_data["id"], self.customer.id)
        self.assertEqual(customer_data["full_name"], "Alice Smith")
        self.assertEqual(customer_data["account_status"], "active")
        for protected_field in ("password", "role", "is_superuser", "is_staff", "username"):
            self.assertNotIn(protected_field, customer_data)

    def test_list_excludes_admin_users_and_superusers(self):
        superuser = User.objects.create_superuser(
            username="customer-role-superuser",
            email="customer-role-superuser@example.com",
            password="SuperPassword123!",
        )
        response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        ids = [customer["id"] for customer in response.data["customers"]]
        self.assertEqual(ids, [self.customer.id])
        self.assertNotIn(self.admin.id, ids)
        self.assertNotIn(superuser.id, ids)

    def test_list_is_ordered_newest_first(self):
        older = User.objects.create_user(
            username="older-managed-customer",
            email="older-managed@example.com",
            password="CustomerPassword123!",
            role="customer",
        )
        newer = User.objects.create_user(
            username="newer-managed-customer",
            email="newer-managed@example.com",
            password="CustomerPassword123!",
            role="customer",
        )
        registered_at = timezone.now()
        User.objects.filter(id=older.id).update(
            date_joined=registered_at - timedelta(days=2)
        )
        User.objects.filter(id=newer.id).update(
            date_joined=registered_at - timedelta(days=1)
        )
        # The setUp customer otherwise retains the newest auto_now_add value
        # and correctly appears before these two historical test records.
        User.objects.filter(id=self.customer.id).update(
            date_joined=registered_at - timedelta(days=3)
        )

        response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        ids = [customer["id"] for customer in response.data["customers"]]
        self.assertEqual(ids, [newer.id, older.id, self.customer.id])

    def test_list_paginates_and_caps_page_size(self):
        for index in range(12):
            User.objects.create_user(
                username=f"page-customer-{index}",
                email=f"page-customer-{index}@example.com",
                password="CustomerPassword123!",
                role="customer",
            )

        response = self.admin_client.get(f"{self.list_url}?page=2&page_size=5")
        capped_response = self.admin_client.get(f"{self.list_url}?page_size=1000")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 13)
        self.assertEqual(response.data["page"], 2)
        self.assertEqual(response.data["page_size"], 5)
        self.assertEqual(len(response.data["customers"]), 5)
        self.assertEqual(capped_response.data["page_size"], 100)

    def test_search_is_case_insensitive_across_name_and_email(self):
        cases = ("alice", "SMITH", "MANAGED-CUSTOMER@EXAMPLE")

        for term in cases:
            with self.subTest(term=term):
                response = self.admin_client.get(self.list_url, {"search": term})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["count"], 1)
                self.assertEqual(response.data["customers"][0]["id"], self.customer.id)

    def test_search_and_pagination_work_together(self):
        matches = []
        for index in range(3):
            matches.append(User.objects.create_user(
                username=f"match-customer-{index}",
                email=f"match-customer-{index}@example.com",
                first_name="Matching",
                last_name=f"Customer{index}",
                password="CustomerPassword123!",
                role="customer",
            ))

        response = self.admin_client.get(
            self.list_url,
            {"search": "MATCHING", "page": 2, "page_size": 2},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 3)
        self.assertEqual(response.data["page"], 2)
        self.assertEqual(len(response.data["customers"]), 1)
        self.assertIn(response.data["customers"][0]["id"], [customer.id for customer in matches])

    def test_empty_search_is_ignored(self):
        response = self.admin_client.get(self.list_url, {"search": "   "})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

    def test_admin_can_retrieve_customer_details_but_not_admin_or_missing_ids(self):
        customer_response = self.admin_client.get(f"{self.list_url}{self.customer.id}/")
        admin_response = self.admin_client.get(f"{self.list_url}{self.admin.id}/")
        missing_response = self.admin_client.get(f"{self.list_url}999999/")

        self.assertEqual(customer_response.status_code, 200)
        self.assertEqual(customer_response.data["customer"]["id"], self.customer.id)
        self.assertEqual(admin_response.status_code, 404)
        self.assertEqual(missing_response.status_code, 404)
        self.assertEqual(admin_response.data["message"], "Customer not found.")

    def test_admin_can_block_and_repeated_block_is_safe(self):
        url = f"{self.list_url}{self.customer.id}/block/"

        response = self.admin_client.post(url, {}, format="json")
        repeated_response = self.admin_client.post(url, {}, format="json")
        self.customer.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["success"])
        self.assertTrue(self.customer.is_blocked)
        self.assertEqual(repeated_response.status_code, 200)
        self.assertEqual(repeated_response.data["message"], "Customer is already blocked.")

    def test_admin_can_unblock_and_repeated_unblock_is_safe(self):
        self.customer.is_blocked = True
        self.customer.save(update_fields=["is_blocked"])
        url = f"{self.list_url}{self.customer.id}/unblock/"

        response = self.admin_client.post(url, {}, format="json")
        repeated_response = self.admin_client.post(url, {}, format="json")
        self.customer.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.customer.is_blocked)
        self.assertEqual(repeated_response.status_code, 200)
        self.assertEqual(repeated_response.data["message"], "Customer is already unblocked.")

    def test_admin_and_superuser_targets_are_not_found_for_status_changes(self):
        superuser = User.objects.create_superuser(
            username="target-superuser",
            email="target-superuser@example.com",
            password="SuperPassword123!",
        )

        for target_id in (self.admin.id, superuser.id, 999999):
            with self.subTest(target_id=target_id):
                response = self.admin_client.post(
                    f"{self.list_url}{target_id}/block/",
                    {},
                    format="json",
                )
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.data["message"], "Customer not found.")

    def test_blocking_customer_revokes_protected_api_and_refresh_access(self):
        refresh = RefreshToken.for_user(self.customer)
        access_token = str(refresh.access_token)
        self.admin_client.post(
            f"{self.list_url}{self.customer.id}/block/",
            {},
            format="json",
        )
        blocked_customer_client = APIClient()
        blocked_customer_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

        protected_response = blocked_customer_client.get("/api/accounts/profile/")
        refresh_response = APIClient().post(
            "/api/token/refresh/",
            {"refresh": str(refresh)},
            format="json",
        )

        self.assertEqual(protected_response.status_code, 403)
        self.assertEqual(refresh_response.status_code, 401)
