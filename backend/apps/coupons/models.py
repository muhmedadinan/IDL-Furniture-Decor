from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower


class Coupon(models.Model):
    class DiscountType(models.TextChoices):
        FIXED = 'fixed', 'Fixed amount'
        PERCENTAGE = 'percentage', 'Percentage'

    code = models.CharField(max_length=64)
    discount_type = models.CharField(max_length=12, choices=DiscountType.choices)
    discount_value = models.DecimalField(max_digits=8, decimal_places=2)
    is_active = models.BooleanField(default=True)
    valid_from = models.DateTimeField(blank=True, null=True)
    valid_until = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('code', 'id')
        constraints = [
            models.UniqueConstraint(Lower('code'), name='coupon_code_ci_uniq'),
            models.CheckConstraint(
                condition=(
                    Q(discount_type='fixed', discount_value=Decimal('300.00'))
                    | Q(discount_type='percentage', discount_value=Decimal('10.00'))
                ),
                name='coupon_value_policy',
            ),
            models.CheckConstraint(
                condition=(
                    Q(valid_from__isnull=True)
                    | Q(valid_until__isnull=True)
                    | Q(valid_until__gt=F('valid_from'))
                ),
                name='coupon_dates_ordered',
            ),
        ]

    def clean(self):
        super().clean()
        if not isinstance(self.code, str):
            raise ValidationError({'code': 'Coupon code is required.'})
        self.code = self.code.strip().upper()
        if not self.code:
            raise ValidationError({'code': 'Coupon code is required.'})
        if self.valid_from and self.valid_until and self.valid_until <= self.valid_from:
            raise ValidationError({'valid_until': 'Expiry must be later than the start time.'})
        if (
            self.discount_type == self.DiscountType.FIXED
            and self.discount_value != Decimal('300.00')
        ) or (
            self.discount_type == self.DiscountType.PERCENTAGE
            and self.discount_value != Decimal('10.00')
        ):
            raise ValidationError({'discount_value': 'Only the approved ₹300 and 10% coupons are supported.'})

    def save(self, *args, **kwargs):
        if isinstance(self.code, str):
            self.code = self.code.strip().upper()
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.code
