from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from apps.products.constants import MAX_CART_ITEM_QUANTITY


class CheckoutIntentQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Checkout intent lifecycle must use the owning service.')

    def delete(self):
        raise ValidationError('Checkout intents are retained for payment reconciliation.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Checkout intents must be created individually.')


class CheckoutIntent(models.Model):
    """Immutable, customer-controlled quote awaiting payment or fulfilment."""

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        EXPIRED = 'expired', 'Explicitly expired by customer'
        FULFILLED = 'fulfilled', 'Fulfilled as an Order'
        WALLET_CREDITED = 'wallet_credited', 'Capture credited to Wallet'
        STOCK_UNAVAILABLE = 'stock_unavailable', 'Stock unavailable before Wallet payment'

    class PaymentMethod(models.TextChoices):
        RAZORPAY = 'razorpay', 'Razorpay'
        WALLET = 'wallet', 'Wallet'

    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='checkout_intents',
    )
    delivery_address = models.ForeignKey(
        'addresses.Address',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='checkout_intents',
    )
    customer_name_snapshot = models.CharField(max_length=150)
    customer_mobile_snapshot = models.CharField(max_length=20)
    delivery_address_line_1_snapshot = models.CharField(max_length=255)
    delivery_address_line_2_snapshot = models.CharField(max_length=255, blank=True)
    delivery_city_snapshot = models.CharField(max_length=100)
    delivery_state_snapshot = models.CharField(max_length=100)
    delivery_postal_code_snapshot = models.CharField(max_length=20)
    delivery_country_snapshot = models.CharField(max_length=100)
    payment_method = models.CharField(max_length=12, choices=PaymentMethod.choices)
    currency = models.CharField(max_length=3, default='INR')
    items_subtotal_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    coupon_code_snapshot = models.CharField(max_length=64, blank=True)
    coupon_discount_inclusive = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    shipping_amount_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    wallet_amount_inclusive = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    razorpay_amount_inclusive = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    idempotency_key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'orders_checkoutintent'
        ordering = ('-created_at', '-id')
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    items_subtotal_inclusive__gte=0,
                    coupon_discount_inclusive__gte=0,
                    shipping_amount_inclusive__gte=0,
                    wallet_amount_inclusive__gte=0,
                    razorpay_amount_inclusive__gte=0,
                ),
                name='orders_intent_amounts_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(coupon_discount_inclusive__lte=models.F('items_subtotal_inclusive')),
                name='orders_intent_coupon_lte_subtotal',
            ),
            models.CheckConstraint(
                condition=Q(
                    razorpay_amount_inclusive=(
                        models.F('items_subtotal_inclusive')
                        + models.F('shipping_amount_inclusive')
                        - models.F('coupon_discount_inclusive')
                        - models.F('wallet_amount_inclusive')
                    )
                ),
                name='orders_intent_tenders_match_total',
            ),
            models.CheckConstraint(
                condition=(
                    Q(status='active', resolved_at__isnull=True)
                    | Q(
                        status__in=[
                            'expired',
                            'fulfilled',
                            'wallet_credited',
                            'stock_unavailable',
                        ],
                        resolved_at__isnull=False,
                    )
                ),
                name='orders_intent_resolution_consistent',
            ),
            models.CheckConstraint(
                condition=(
                    Q(payment_method='razorpay', razorpay_amount_inclusive__gt=0)
                    | Q(
                        payment_method='wallet',
                        razorpay_amount_inclusive=0,
                        wallet_amount_inclusive__gt=0,
                    )
                ),
                name='orders_intent_payment_method_valid',
            ),
        ]

    objects = CheckoutIntentQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Checkout intent quote fields are immutable; use lifecycle services.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'Checkout intent {self.pk} for customer {self.customer_id}'

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Checkout intents are retained for payment reconciliation.')


class CheckoutIntentItemQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Checkout intent item snapshots are immutable.')

    def delete(self):
        raise ValidationError('Checkout intent item snapshots are retained for reconciliation.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Checkout intent item snapshots must be created individually.')


class CheckoutIntentItem(models.Model):
    intent = models.ForeignKey(CheckoutIntent, on_delete=models.PROTECT, related_name='items')
    product = models.ForeignKey(
        'catalog.Product',
        on_delete=models.PROTECT,
        related_name='checkout_intent_items',
    )
    cart_item_id_snapshot = models.PositiveBigIntegerField(null=True, blank=True)
    product_name_snapshot = models.CharField(max_length=255)
    original_unit_price_inclusive = models.DecimalField(max_digits=12, decimal_places=2)
    discount_percentage_snapshot = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    offer_discount_inclusive_snapshot = models.DecimalField(
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        max_digits=12,
    )
    offer_id_snapshot = models.PositiveBigIntegerField(blank=True, editable=False, null=True)
    offer_name_snapshot = models.CharField(blank=True, editable=False, max_length=120)
    unit_price_inclusive = models.DecimalField(max_digits=12, decimal_places=2)
    quantity = models.PositiveIntegerField(
        validators=[
            MinValueValidator(1),
            MaxValueValidator(MAX_CART_ITEM_QUANTITY),
        ],
    )
    line_total_inclusive = models.DecimalField(max_digits=16, decimal_places=2)

    class Meta:
        db_table = 'orders_checkoutintentitem'
        ordering = ('product_id', 'id')
        constraints = [
            models.UniqueConstraint(
                fields=('intent', 'product'),
                name='orders_intent_item_product_uniq',
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='orders_intent_item_qty_positive',
            ),
            models.CheckConstraint(
                condition=Q(
                    line_total_inclusive=(
                        models.F('unit_price_inclusive') * models.F('quantity')
                    )
                ),
                name='orders_intent_item_total_matches',
            ),
            models.CheckConstraint(
                condition=Q(offer_discount_inclusive_snapshot__gte=0),
                name='orders_intent_offer_discount_nonnegative',
            ),
        ]

    objects = CheckoutIntentItemQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Checkout intent item snapshots are immutable.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Checkout intent item snapshots are retained for reconciliation.')
