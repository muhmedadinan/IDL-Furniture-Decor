from datetime import timedelta
from django.utils import timezone
from django.db import transaction
from apps.auth.models import OTPVerification


OTP_RESEND_COOLDOWN = 60
OTP_MAX_SENDS = 3
OTP_SEND_WINDOW = 15
OTP_MAX_ATTEMPTS = 5


def can_send_otp(user, purpose):
    """
    Check whether the user can request another OTP.
    """

    now = timezone.now()

    recent_otps = OTPVerification.objects.filter(
        user=user,
        purpose=purpose,
        created_at__gte=now - timedelta(minutes=OTP_SEND_WINDOW)
    )

    # Maximum 3 OTP requests in 15 minutes.
    if recent_otps.count() >= OTP_MAX_SENDS:
        return False, "Maximum OTP requests reached. Try again later."

    # Enforce 60-second resend cooldown.
    latest_otp = recent_otps.order_by('-created_at').first()

    if latest_otp:
        elapsed = (now - latest_otp.created_at).total_seconds()

        if elapsed < OTP_RESEND_COOLDOWN:
            remaining = int(OTP_RESEND_COOLDOWN - elapsed) + 1

            return False, (
                f"Please wait {remaining} seconds before requesting another OTP."
            )

    return True, None


def record_failed_otp_attempt(otp_record):
    otp_record.attempt_count += 1

    if otp_record.attempt_count >= OTP_MAX_ATTEMPTS:
        otp_record.is_used = True

    otp_record.save(
        update_fields=['attempt_count', 'is_used']
    )

    return not otp_record.is_used


def reset_otp_attempts(otp_record):
    """
    Reset attempts after generating a new OTP.
    """

    otp_record.attempt_count = 0
    otp_record.save(update_fields=['attempt_count'])

