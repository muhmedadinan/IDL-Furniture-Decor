import re

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from common.indian_states import get_canonical_state_name, get_gst_state_code


GSTIN_REGEX = re.compile(r'^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$')
INVOICE_PREFIX_REGEX = re.compile(r'^[A-Z0-9][A-Z0-9/-]{0,15}$')

REQUIRED_INVOICE_SELLER_FIELDS = (
    'store_name',
    'address_line_1',
    'city',
    'state',
    'postal_code',
    'country',
    'phone',
    'email',
    'gstin',
)


class StoreConfiguration(models.Model):
    """Singleton store legal profile used for GST invoices.

    All legal values intentionally default to blank so no GSTIN, address, or
    contact detail is ever fabricated.
    """

    SINGLETON_PK = 1

    id = models.PositiveSmallIntegerField(
        primary_key=True,
        default=SINGLETON_PK,
        editable=False,
    )
    store_name = models.CharField(max_length=150, blank=True)
    store_logo = models.ImageField(upload_to='store/', blank=True, null=True)
    address_line_1 = models.CharField(max_length=255, blank=True)
    address_line_2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=100, blank=True, default='India')
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(max_length=254, blank=True)
    gstin = models.CharField(max_length=15, blank=True)
    invoice_prefix = models.CharField(max_length=16, default='INV')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'settings_storeconfiguration'
        constraints = [
            models.CheckConstraint(
                condition=Q(id=1),
                name='settings_store_config_one',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        self.store_name = (self.store_name or '').strip()
        self.address_line_1 = (self.address_line_1 or '').strip()
        self.address_line_2 = (self.address_line_2 or '').strip()
        self.city = (self.city or '').strip()
        self.state = (self.state or '').strip()
        self.postal_code = (self.postal_code or '').strip()
        self.country = (self.country or '').strip()
        self.phone = (self.phone or '').strip()
        self.email = (self.email or '').strip()
        self.gstin = (self.gstin or '').strip().upper()
        self.invoice_prefix = (self.invoice_prefix or 'INV').strip().upper()

        if self.state:
            canonical_state = get_canonical_state_name(self.state)
            if canonical_state is None:
                errors['state'] = 'Select a valid Indian state or union territory.'
            else:
                self.state = canonical_state

        if self.gstin and not GSTIN_REGEX.match(self.gstin):
            errors['gstin'] = 'Enter a valid 15-character GSTIN.'
        elif self.gstin and self.state and 'state' not in errors:
            expected_code = get_gst_state_code(self.state)
            if expected_code and self.gstin[:2] != expected_code:
                errors['gstin'] = (
                    f'GSTIN state code ({self.gstin[:2]}) does not match '
                    f'{self.state} ({expected_code}).'
                )
        if not INVOICE_PREFIX_REGEX.match(self.invoice_prefix):
            errors['invoice_prefix'] = (
                'Invoice prefix must use uppercase letters, digits, hyphens, or slashes (max 16 chars).'
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.pk = self.SINGLETON_PK
        self.full_clean()
        return super().save(*args, **kwargs)

    def missing_invoice_fields(self):
        return [
            field_name
            for field_name in REQUIRED_INVOICE_SELLER_FIELDS
            if not (getattr(self, field_name, '') or '').strip()
        ]

    @property
    def is_invoice_ready(self):
        return not self.missing_invoice_fields()

    def build_seller_snapshot(self, *, request=None):
        logo_url = ''
        if self.store_logo:
            try:
                raw_url = self.store_logo.url
                logo_url = request.build_absolute_uri(raw_url) if request and raw_url.startswith('/') else raw_url
            except ValueError:
                logo_url = ''
        return {
            'store_name': self.store_name,
            'store_logo_url': logo_url,
            'store_logo_name': self.store_logo.name if self.store_logo else '',
            'address_line_1': self.address_line_1,
            'address_line_2': self.address_line_2,
            'city': self.city,
            'state': self.state,
            'postal_code': self.postal_code,
            'country': self.country,
            'phone': self.phone,
            'email': self.email,
            'gstin': self.gstin,
            'invoice_prefix': self.invoice_prefix,
        }

    def __str__(self):
        return self.store_name or 'Store Configuration'
