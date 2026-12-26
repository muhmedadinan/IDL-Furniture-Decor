import sys
from types import ModuleType
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.db import IntegrityError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import OTPVerification, User
from .services.google_identity import (
    GoogleIdentity,
    GoogleIdentityError,
    identity_from_verified_claims,
    verify_google_credential,
)


def identity(subject="google-sub", email="customer@gmail.com", name="Google Customer", domain=""):
    return GoogleIdentity(subject, email, name, email.rsplit("@", 1)[1], domain)


@override_settings(
    GOOGLE_OAUTH_CLIENT_ID="test-web-client.apps.googleusercontent.com",
    REST_FRAMEWORK={
        "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
        "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
        "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.ScopedRateThrottle"],
        "DEFAULT_THROTTLE_RATES": {"google_auth": "10/minute", "google_linking": "5/minute"},
    },
)
class GoogleAuthenticationAPITests(TestCase):
    auth_url = "/api/accounts/google-auth/"
    link_url = "/api/accounts/google-link/"

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def google_auth(self, verified_identity=None):
        with patch("apps.auth.views.verify_google_credential", return_value=verified_identity or identity()):
            return self.client.post(self.auth_url, {"credential": "mock-id-token"}, format="json")

    def test_new_authoritative_google_customer_gets_existing_customer_jwt_contract(self):
        response = self.google_auth()
        user = User.objects.get(email="customer@gmail.com")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), {"success", "message", "tokens", "user"})
        self.assertEqual(response.data["user"]["id"], user.id)
        self.assertEqual(response.data["user"]["role"], "customer")
        self.assertTrue(response.data["tokens"]["access"])
        self.assertTrue(response.data["tokens"]["refresh"])
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password("not-a-real-password" ) is False)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.google_subject, "google-sub")

    def test_existing_subject_logs_in_without_duplicate(self):
        user = User.objects.create_user("google-user", "customer@gmail.com", password=None, role="customer", google_subject="google-sub")
        response = self.google_auth()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["user"]["id"], user.id)
        self.assertEqual(User.objects.filter(email__iexact=user.email).count(), 1)

    def test_gmail_email_match_does_not_automatically_link_existing_customer(self):
        user = User.objects.create_user("gmail-customer", "customer@gmail.com", password="OriginalPassword123!", role="customer", is_active=True)
        old_hash = user.password
        response = self.google_auth()
        user.refresh_from_db()
        self.assertEqual(response.status_code, 409)
        self.assertIsNone(user.google_subject)
        self.assertEqual(user.password, old_hash)
        self.assertNotIn("tokens", response.data)

    def test_workspace_email_match_does_not_automatically_link_existing_customer(self):
        user = User.objects.create_user("workspace-customer", "worker@workspace.test", password="OriginalPassword123!", role="customer", is_active=True)
        response = self.google_auth(identity("workspace-sub", user.email, "Workspace Customer", "workspace.test"))
        user.refresh_from_db()
        self.assertEqual(response.status_code, 409)
        self.assertIsNone(user.google_subject)
        self.assertNotIn("tokens", response.data)

    def test_new_workspace_customer_registers_and_can_sign_in_by_subject(self):
        workspace_identity = identity("new-workspace-sub", "new-workspace@workspace.test", "New Workspace Customer", "workspace.test")
        registered = self.google_auth(workspace_identity)
        user = User.objects.get(email=workspace_identity.email)
        signed_in = self.google_auth(workspace_identity)
        self.assertEqual(registered.status_code, 200)
        self.assertEqual(signed_in.status_code, 200)
        self.assertEqual(registered.data["user"]["id"], user.id)
        self.assertEqual(signed_in.data["user"]["id"], user.id)
        self.assertTrue(user.is_active)
        self.assertEqual(user.google_subject, workspace_identity.subject)

    def test_non_authoritative_identities_are_rejected_uniformly_before_account_access(self):
        accounts = [
            User.objects.create_user("provider-existing", "existing@outlook.example", password="ExistingPassword123!", role="customer", is_active=True),
            User.objects.create_user("provider-blocked", "blocked@yahoo.example", password=None, role="customer", is_active=True, is_blocked=True),
            User.objects.create_user("provider-inactive", "inactive@mail.example", password=None, role="customer", is_active=False),
            User.objects.create_user("provider-admin", "admin@outlook.example", password="AdminPassword123!", role="admin", is_active=True),
            User.objects.create_user("provider-staff", "staff@yahoo.example", password="StaffPassword123!", role="customer", is_active=True, is_staff=True),
            User.objects.create_superuser("provider-superuser", "superuser@mail.example", password="SuperPassword123!"),
            User.objects.create_user("provider-linked", "linked@outlook.example", password=None, role="customer", is_active=True, google_subject="linked-provider-sub"),
        ]
        original_states = [(user.is_active, user.is_blocked, user.google_subject, user.password) for user in accounts]
        identities = [
            (f"provider-sub-{index}", user.email)
            for index, user in enumerate(accounts)
        ]
        identities[-1] = (accounts[-1].google_subject, accounts[-1].email)
        identities.append(("new-provider-sub", "new-provider@yahoo.example"))

        with patch("apps.auth.views.send_registration_otp") as send_otp, \
             patch.object(User.objects, "select_for_update", side_effect=AssertionError("Account lookup must not run")) as lookup, \
             patch.object(User.objects, "create_user", side_effect=AssertionError("Account creation must not run")) as create_user:
            responses = [
                self.google_auth(identity(subject, email))
                for subject, email in identities
            ]

        expected = {
            "success": False,
            "code": "google_provider_not_supported",
            "message": "Google sign-in is available for verified Gmail and Google Workspace accounts. Use email and password for other providers; you can connect Google later from Account Security.",
        }
        self.assertTrue(all(response.status_code == 403 for response in responses))
        self.assertTrue(all(response.data == expected for response in responses))
        self.assertTrue(all("tokens" not in response.data for response in responses))
        lookup.assert_not_called()
        create_user.assert_not_called()
        send_otp.assert_not_called()
        self.assertEqual(
            [(user.is_active, user.is_blocked, user.google_subject, user.password) for user in accounts],
            original_states,
        )
        self.assertFalse(User.objects.filter(email="new-provider@yahoo.example").exists())
        self.assertEqual(OTPVerification.objects.count(), 0)

    def test_non_gmail_workspace_identity_requires_a_valid_hosted_domain_claim(self):
        claims = {
            "iss": "https://accounts.google.com",
            "aud": "test-web-client.apps.googleusercontent.com",
            "sub": "workspace-user",
            "email": "worker@workspace.example",
            "email_verified": True,
        }
        identity_without_hd = identity_from_verified_claims(claims, "test-web-client.apps.googleusercontent.com")
        self.assertFalse(identity_without_hd.email_is_authoritative)
        with self.assertRaises(GoogleIdentityError):
            identity_from_verified_claims({**claims, "hd": "not a valid domain"}, "test-web-client.apps.googleusercontent.com")

    def test_admin_blocked_and_inactive_accounts_never_receive_tokens(self):
        for account in (
            User.objects.create_user("google-admin", "admin@gmail.com", password="AdminPassword123!", role="admin", is_active=True),
            User.objects.create_user("google-blocked", "blocked@gmail.com", password=None, role="customer", is_active=True, is_blocked=True),
            User.objects.create_user("google-pending", "pending@gmail.com", password=None, role="customer", is_active=False),
            User.objects.create_superuser("google-superuser", "superuser@gmail.com", password="SuperPassword123!"),
        ):
            with self.subTest(email=account.email):
                response = self.google_auth(identity(f"sub-{account.username}", account.email))
                self.assertEqual(response.status_code, 403)
                self.assertNotIn("tokens", response.data)

    def test_integrity_error_fallback_never_authenticates_staff_customer(self):
        staff_customer = User.objects.create_user(
            "staff-google-customer",
            "staff@gmail.com",
            password=None,
            role="customer",
            is_active=True,
            is_staff=True,
            google_subject="google-sub",
        )
        with patch("apps.auth.views.verify_google_credential", return_value=identity()), \
             patch.object(User.objects, "select_for_update") as select_for_update, \
             patch.object(User.objects, "create_user", side_effect=IntegrityError):
            select_for_update.return_value.filter.return_value.first.return_value = None
            response = self.client.post(self.auth_url, {"credential": "mock-id-token"}, format="json")

        self.assertEqual(response.status_code, 409)
        self.assertNotIn("tokens", response.data)
        self.assertTrue(staff_customer.is_staff)


    def test_different_existing_google_subject_is_not_replaced(self):
        user = User.objects.create_user("linked-customer", "person@gmail.com", password=None, role="customer", is_active=True, google_subject="old-sub")
        response = self.google_auth(identity("new-sub", user.email))
        user.refresh_from_db()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(user.google_subject, "old-sub")

    def test_invalid_google_token_is_rejected_without_token_leak(self):
        with patch("apps.auth.views.verify_google_credential", side_effect=GoogleIdentityError("invalid")):
            response = self.client.post(self.auth_url, {"credential": "secret-token"}, format="json")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("secret-token", str(response.data))
        self.assertNotIn("tokens", response.data)

    def test_unexpected_payload_fields_are_rejected(self):
        response = self.client.post(self.auth_url, {"credential": "token", "email": "admin@example.com", "role": "admin"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_explicit_link_requires_customer_and_links_only_verified_identity_subject(self):
        user = User.objects.create_user("link-customer", "person@example.org", password="OriginalPassword123!", role="customer", is_active=True)
        self.client.force_authenticate(user=user)
        with patch("apps.auth.views.verify_google_credential", return_value=identity("link-sub", "different@gmail.com")):
            response = self.client.post(self.link_url, {"credential": "mock-id-token"}, format="json")
        user.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(user.google_subject, "link-sub")
        self.assertTrue(user.check_password("OriginalPassword123!"))
        self.assertNotIn("tokens", response.data)

    def test_customer_can_explicitly_link_a_non_authoritative_google_identity(self):
        user = User.objects.create_user("outlook-link", "person@outlook.example", password="OriginalPassword123!", role="customer", is_active=True)
        self.client.force_authenticate(user=user)
        with patch("apps.auth.views.verify_google_credential", return_value=identity("outlook-sub", "person@outlook.example")):
            response = self.client.post(self.link_url, {"credential": "mock-id-token"}, format="json")
        user.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(user.google_subject, "outlook-sub")
        self.assertTrue(user.check_password("OriginalPassword123!"))

    def test_explicit_link_rejects_anonymous_admin_blocked_and_existing_identity(self):
        anonymous = self.client.post(self.link_url, {"credential": "token"}, format="json")
        self.assertEqual(anonymous.status_code, 401)
        for user in (
            User.objects.create_user("link-admin", "link-admin@example.org", password="AdminPassword123!", role="admin", is_active=True),
            User.objects.create_user("link-blocked", "link-blocked@example.org", password=None, role="customer", is_active=True, is_blocked=True),
            User.objects.create_user("link-staff", "link-staff@example.org", password="StaffPassword123!", role="customer", is_active=True, is_staff=True),
            User.objects.create_superuser("link-superuser", "link-superuser@example.org", password="SuperPassword123!"),
        ):
            self.client.force_authenticate(user=user)
            status_response = self.client.get(self.link_url)
            self.assertEqual(status_response.status_code, 403)
            with patch("apps.auth.views.verify_google_credential", return_value=identity()):
                denied = self.client.post(self.link_url, {"credential": "mock-id-token"}, format="json")
            self.assertEqual(denied.status_code, 403)

        current = User.objects.create_user("link-current", "current@example.org", password=None, role="customer", is_active=True)
        other = User.objects.create_user("link-other", "other@example.org", password=None, role="customer", is_active=True, google_subject="owned-sub")
        self.client.force_authenticate(user=current)
        with patch("apps.auth.views.verify_google_credential", return_value=identity("owned-sub", "other@gmail.com")):
            duplicate = self.client.post(self.link_url, {"credential": "token"}, format="json")
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.data["message"], "This Google account cannot be connected. Please verify the account and try again.")
        self.assertIsNone(current.google_subject)
        self.assertEqual(other.google_subject, "owned-sub")

    def test_link_conflict_messages_do_not_reveal_identity_ownership(self):
        user = User.objects.create_user("already-linked", "already@example.org", password=None, role="customer", is_active=True, google_subject="current-sub")
        self.client.force_authenticate(user=user)
        with patch("apps.auth.views.verify_google_credential", return_value=identity("different-sub", "another@gmail.com")):
            response = self.client.post(self.link_url, {"credential": "mock-id-token"}, format="json")
        user.refresh_from_db()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["message"], "This Google account cannot be connected. Please verify the account and try again.")
        self.assertEqual(user.google_subject, "current-sub")

    def test_customer_google_authentication_is_rate_limited(self):
        responses = [self.google_auth() for _ in range(11)]
        self.assertTrue(all(response.status_code == 200 for response in responses[:10]))
        self.assertEqual(responses[-1].status_code, 429)


class GoogleIdentityVerificationTests(TestCase):
    client_id = "test-web-client.apps.googleusercontent.com"

    def verified_claims(self, **overrides):
        return {
            "iss": "https://accounts.google.com",
            "aud": self.client_id,
            "sub": "stable-subject",
            "email": "person@gmail.com",
            "email_verified": True,
            "name": "Verified Person",
            **overrides,
        }

    def test_verified_claims_yield_stable_subject_and_authoritative_gmail(self):
        verified = identity_from_verified_claims(self.verified_claims(), self.client_id)
        self.assertEqual(verified.subject, "stable-subject")
        self.assertEqual(verified.email, "person@gmail.com")
        self.assertTrue(verified.email_is_authoritative)

    def test_wrong_audience_issuer_missing_subject_and_unverified_email_are_rejected(self):
        cases = (
            {"aud": "another-client"},
            {"iss": "https://attacker.example"},
            {"sub": ""},
            {"email_verified": False},
        )
        for claims in cases:
            with self.subTest(claims=claims), self.assertRaises(GoogleIdentityError):
                identity_from_verified_claims(self.verified_claims(**claims), self.client_id)

    @override_settings(GOOGLE_OAUTH_CLIENT_ID="test-web-client.apps.googleusercontent.com")
    def test_library_verifies_signature_expiration_and_audience_before_claim_processing(self):
        claims = self.verified_claims()
        request_module = ModuleType("google.auth.transport.requests")
        request_module.Request = lambda: "mock-request"
        id_token_module = ModuleType("google.oauth2.id_token")
        verifier = Mock(return_value=claims)
        id_token_module.verify_oauth2_token = verifier
        modules = {
            "google": ModuleType("google"),
            "google.auth": ModuleType("google.auth"),
            "google.auth.transport": ModuleType("google.auth.transport"),
            "google.auth.transport.requests": request_module,
            "google.oauth2": ModuleType("google.oauth2"),
            "google.oauth2.id_token": id_token_module,
        }
        modules["google"].auth = modules["google.auth"]
        modules["google.auth"].transport = modules["google.auth.transport"]
        modules["google.auth.transport"].requests = request_module
        modules["google"].oauth2 = modules["google.oauth2"]
        modules["google.oauth2"].id_token = id_token_module
        for package_name in ("google", "google.auth", "google.auth.transport", "google.oauth2"):
            modules[package_name].__path__ = []
        with patch.dict(sys.modules, modules):
            verified = verify_google_credential("sensitive-credential")
        self.assertEqual(verified.subject, "stable-subject")
        verifier.assert_called_once_with("sensitive-credential", "mock-request", self.client_id)
        verifier.side_effect = ValueError("expired or invalid audience")
        with patch.dict(sys.modules, modules), self.assertRaises(GoogleIdentityError):
            verify_google_credential("expired-credential")

