from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q


class Offer(models.Model):
    class DiscountType(models.TextChoices):
        FIXED = 'fixed', 'Fixed amount'
        PERCENTAGE = 'percentage', 'Percentage'

    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    discount_type = models.CharField(max_length=12, choices=DiscountType.choices)
    discount_value = models.DecimalField(max_digits=10, decimal_places=2)
    eligible_products = models.ManyToManyField(
        'catalog.Product', blank=True, related_name='eligible_offers',
    )
    eligible_categories = models.ManyToManyField(
        'category.Category', blank=True, related_name='eligible_offers',
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    is_active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-starts_at', '-id')
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_type__in=['fixed', 'percentage']),
                name='offers_discount_type_valid',
            ),
            models.CheckConstraint(
                condition=Q(discount_value__gt=Decimal('0.00')),
                name='offers_discount_value_positive',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(discount_type='percentage')
                    | Q(discount_value__lte=Decimal('99.00'))
                ),
                name='offers_percentage_at_most_99',
            ),
            models.CheckConstraint(
                condition=Q(ends_at__gt=F('starts_at')),
                name='offers_dates_ordered',
            ),
        ]
        indexes = [
            models.Index(fields=('is_active', 'starts_at', 'ends_at'), name='offers_active_dates_idx'),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if not (self.name or '').strip():
            errors['name'] = 'Offer name is required.'
        if self.discount_value is not None and self.discount_value <= Decimal('0.00'):
            errors['discount_value'] = 'Offer discount must be greater than zero.'
        if (
            self.discount_type == self.DiscountType.PERCENTAGE
            and self.discount_value is not None
            and self.discount_value > Decimal('99.00')
        ):
            errors['discount_value'] = 'Percentage discount must be 99% or less.'
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors['ends_at'] = 'Offer end must be later than its start.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if isinstance(self.name, str):
            self.name = self.name.strip()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name
