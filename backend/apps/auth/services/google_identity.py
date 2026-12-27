"""Verify Google Identity Services ID tokens without trusting client claims."""

import re
from dataclasses import dataclass
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.validators import validate_email
from django.core.exceptions import ValidationError


class GoogleIdentityError(Exception):
    """Raised when a Google credential is invalid or cannot be verified."""


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    full_name: str
    email_domain: str
    hosted_domain: str

    @property
    def email_is_authoritative(self):
        return self.email_domain == "gmail.com" or bool(self.hosted_domain)


def verify_google_credential(credential):
    client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "").strip()
    if not client_id:
        raise ImproperlyConfigured("Google OAuth client ID is not configured.")

    try:
        from google.auth.transport.requests import Request
        from google.oauth2 import id_token

        claims = id_token.verify_oauth2_token(credential, Request(), client_id)
    except Exception as exc:
        raise GoogleIdentityError("Google credential could not be verified.") from exc

    return identity_from_verified_claims(claims, client_id)


def identity_from_verified_claims(claims, client_id):
    """Validate security-relevant claims returned by the verified-token API."""
    if not isinstance(claims, dict):
        raise GoogleIdentityError("Google credential claims are invalid.")
    issuer = claims.get("iss")
    if issuer not in {"accounts.google.com", "https://accounts.google.com"}:
        raise GoogleIdentityError("Google credential issuer is invalid.")
    if claims.get("aud") != client_id:
        raise GoogleIdentityError("Google credential audience is invalid.")

    subject = claims.get("sub")
    email = claims.get("email")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 255:
        raise GoogleIdentityError("Google credential subject is invalid.")
    if not isinstance(email, str) or claims.get("email_verified") is not True:
        raise GoogleIdentityError("A verified Google email address is required.")

    email = email.strip().lower()
    try:
        validate_email(email)
    except (ValidationError, ValueError) as exc:
        raise GoogleIdentityError("Google credential email is invalid.") from exc

    hosted_domain = claims.get("hd")
    if hosted_domain is not None:
        if not isinstance(hosted_domain, str) or not re.fullmatch(
            r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
            hosted_domain.lower(),
        ):
            raise GoogleIdentityError("Google hosted domain is invalid.")
        hosted_domain = hosted_domain.lower()
    else:
        hosted_domain = ""

    try:
        full_name = str(claims.get("name", "")).strip()[:150]
    except Exception:
        full_name = ""
    return GoogleIdentity(
        subject=subject,
        email=email,
        full_name=full_name,
        email_domain=email.rsplit("@", 1)[1],
        hosted_domain=hosted_domain,
    )
