from django.db import models
from django.contrib.auth.models import AbstractUser
from django.conf import settings

# Create your models here.

# AbstractUser: Django default User model features namukku inherit cheyyan pattum. 
# Password hashing, username, password, first name, last name etc. already available aanu.
class User(AbstractUser):
    ROLE_CHOICES = (
        ('customer', 'Customer'),
        ('admin', 'Admin'),
    )

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='customer')
    is_blocked = models.BooleanField(default=False)
    profile_image = models.ImageField(upload_to='profile_images/', blank=True, null=True)
    google_subject = models.CharField(max_length=255, unique=True, null=True, blank=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['username']

    def __str__(self):
        return self.email


class OTPVerification(models.Model):
    PURPOSE_CHOICES = [
        ('registration', 'Registration'),
        ('password_reset', 'Password Reset'),
        ('email_change', 'Email Change'),
    ]

    # OTP ethu user-inte aanennu identify cheyyan
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='otp_verifications'
    )

    # OTP plain text aayi store cheyyathe hashed format-il store cheyyan
    otp_hash = models.CharField(max_length=128)

    # Purpose using identify the registration OTP or password reset OTP field
    purpose = models.CharField(
        max_length=20,
        choices=PURPOSE_CHOICES,
        default='registration'
    )

    new_email = models.EmailField(max_length=254, blank=True, null=True)

    # tracks incorrect OTP attempts.
    attempt_count = models.PositiveSmallIntegerField(default=0)
    
    # tracks when the OTP was last sent, so we can enforce resend cooldown.
    last_sent_at = models.DateTimeField(null=True, blank=True)

    # OTP create cheytha time
    created_at = models.DateTimeField(auto_now_add=True)

    # OTP already verify cheytho ennu check cheyyan
    is_used = models.BooleanField(default=False)

    # OTP expire aakunna time
    expires_at = models.DateTimeField()

    def __str__(self):
        return f"{self.purpose} OTP for {self.user.email}"


class PasswordResetToken(models.Model):

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='password_reset_tokens'
    )

    token_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    def __str__(self):
        return f"Password reset token for {self.user.email}"


