from io import BytesIO
import tempfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.test.utils import override_settings
from PIL import Image
from rest_framework.test import APIClient

from .models import User


class PasswordResetWorkflowTests(TestCase):
    @patch("accounts.views.send_password_reset_otp")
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

    @patch("accounts.views.send_password_reset_otp")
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
    @patch("accounts.views.send_registration_otp")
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
        media_override = override_settings(MEDIA_ROOT=self.media_directory.name)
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

        second_upload = self.client.post(
            "/api/accounts/profile/image/",
            {"profile_image": self.make_image("second.jpg")},
            format="multipart",
        )
        self.assertEqual(second_upload.status_code, 200)
        self.assertFalse(storage.exists(first_image_name))

        stored_user.refresh_from_db()
        current_image_name = stored_user.profile_image.name
        delete_response = self.client.delete("/api/accounts/profile/image/")
        self.assertEqual(delete_response.status_code, 200)
        self.assertIsNone(delete_response.data["profile_image"])
        self.assertFalse(storage.exists(current_image_name))

        missing_image_response = self.client.delete("/api/accounts/profile/image/")
        self.assertEqual(missing_image_response.status_code, 404)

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

    @patch("accounts.views.send_email_change_otp")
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
