from django.conf import settings
from django.core.mail import send_mail


def send_registration_otp(email, otp):

    subject = "IDL Furniture & Decor - Email Verification"

    message = f"""
Hello,

Thank you for registering with IDL Furniture & Decor.

Your email verification OTP is:

{otp}

This OTP is valid for 5 minutes.

Please do not share this OTP with anyone.

If you did not request this registration, please ignore this email.

Regards,
IDL Furniture & Decor Team
"""

    return send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=False
    )



def send_password_reset_otp(email, otp):

    subject = "IDL Furniture & Decor - Password Reset"

    message = f"""
Hello,

We received a request to reset your IDL Furniture & Decor account password.

Your password reset OTP is:

{otp}

This OTP is valid for 5 minutes.

If you did not request a password reset, please ignore this email.

Please do not share this OTP with anyone.

Regards,
IDL Furniture & Decor Team
"""

    return send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=False
    )


def send_email_change_otp(email, otp):
    subject = "IDL Furniture & Decor - Email Change Verification"

    message = f"""
Hello,

We received a request to change your IDL Furniture & Decor account email.

Your email verification OTP is:

{otp}

This OTP is valid for 5 minutes.

If you did not request this change, please ignore this email.

Please do not share this OTP with anyone.

Regards,
IDL Furniture & Decor Team
"""

    return send_mail(
        subject=subject,
        message=message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=False
    )


