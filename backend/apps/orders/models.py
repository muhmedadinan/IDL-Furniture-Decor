from decimal import Decimal, InvalidOperation
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from common.constants import MAX_CART_ITEM_QUANTITY
from apps.orders.constants import MAX_COD_ORDER_TOTAL


class CommerceConfiguration(models.Model):
    SINGLETON_PK = 1

    id = models.PositiveSmallIntegerField(
        primary_key=True,
        default=SINGLETON_PK,
        editable=False,
    )
    shipping_amount_inclusive = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('50.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'catalog_commerceconfiguration'
        constraints = [
            models.CheckConstraint(
                condition=Q(id=1),
                name='catalog_commerce_config_one',
            ),
            models.CheckConstraint(
                condition=Q(shipping_amount_inclusive__gte=Decimal('0.00')),
                name='catalog_commerce_ship_nonneg',
            ),
        ]

    def clean(self):
        super().clean()
        if self.shipping_amount_inclusive is not None:
            try:
                amount = Decimal(str(self.shipping_amount_inclusive))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValidationError({
                    'shipping_amount_inclusive': 'Enter a valid shipping amount.',
                }) from exc
            if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
                raise ValidationError({
                    'shipping_amount_inclusive': (
                        'Shipping must be nonnegative with no more than two decimal places.'
                    ),
                })

    def save(self, *args, **kwargs):
        self.pk = self.SINGLETON_PK
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('The commerce configuration cannot be deleted.')

    def __str__(self):
        return 'Commerce configuration'


class OrderQuerySet(models.QuerySet):
    SNAPSHOT_FIELDS = {
        'customer',
        'customer_name_snapshot',
        'customer_mobile_snapshot',
        'delivery_address_line_1_snapshot',
        'delivery_address_line_2_snapshot',
        'delivery_city_snapshot',
        'delivery_state_snapshot',
        'delivery_postal_code_snapshot',
        'delivery_country_snapshot',
        'payment_method',
        'currency',
        'items_subtotal_inclusive',
        'shipping_amount_inclusive',
        'coupon_discount_inclusive',
        'coupon_code_snapshot',
        'wallet_amount_inclusive',
        'payable_total_inclusive',
        'checkout_idempotency_key',
        'checkout_request_fingerprint',
        'order_number',
        'coupon_discount_inclusive',
        'wallet_amount_inclusive',
        'checkout_intent',
    }
    CONTROLLED_FIELDS = SNAPSHOT_FIELDS | {
        'status',
        'payment_status',
        'cancellation_reason',
        'confirmed_at',
        'shipped_at',
        'out_for_delivery_at',
        'delivered_at',
        'cancelled_at',
        'expired_at',
        'cod_collected_at',
        'cod_collected_by',
        'cod_collected_by_id',
        'cod_collection_idempotency_key',
        'payment_verification_reference',
        'payment_verified_at',
    }

    def update(self, **kwargs):
        if self.CONTROLLED_FIELDS.intersection(kwargs) or (
            kwargs.get('delivery_address') is not None
            or kwargs.get('delivery_address_id') is not None
        ):
            raise ValidationError(
                'Order snapshots and status must be changed through the order transition flow.'
            )
        return super().update(**kwargs)

    def delete(self):
        raise ValidationError('Orders are retained as historical records and cannot be deleted.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Orders must be created individually so initial history is recorded.')

    def create_cod_order_with_items(self, *, items, **order_fields):
        """Compatibility entry point routed through the Orders service."""
        from apps.orders.services import create_cod_order_with_items

        return create_cod_order_with_items(items=items, **order_fields)


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = 'pending_payment', 'Pending payment'
        CONFIRMED = 'confirmed', 'Confirmed'
        PROCESSING = 'processing', 'Processing'
        SHIPPED = 'shipped', 'Shipped'
        OUT_FOR_DELIVERY = 'out_for_delivery', 'Out for delivery'
        DELIVERED = 'delivered', 'Delivered'
        CANCELLED = 'cancelled', 'Cancelled'
        EXPIRED = 'expired', 'Expired'

    class PaymentMethod(models.TextChoices):
        RAZORPAY = 'razorpay', 'Razorpay'
        COD = 'cod', 'Cash on delivery'
        WALLET = 'wallet', 'Wallet'

    class PaymentStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        AUTHORIZED = 'authorized', 'Authorized'
        PAID = 'paid', 'Paid'
        FAILED = 'failed', 'Failed'
        REFUND_PENDING = 'refund_pending', 'Refund pending'
        PARTIALLY_REFUNDED = 'partially_refunded', 'Partially refunded'
        REFUNDED = 'refunded', 'Refunded'

    TRANSITIONS = {
        Status.PENDING_PAYMENT: {Status.CONFIRMED, Status.CANCELLED},
        Status.CONFIRMED: {Status.PROCESSING, Status.CANCELLED},
        Status.PROCESSING: {Status.SHIPPED, Status.CANCELLED},
        Status.SHIPPED: {Status.OUT_FOR_DELIVERY},
        Status.OUT_FOR_DELIVERY: {Status.DELIVERED},
        Status.DELIVERED: set(),
        Status.CANCELLED: set(),
        Status.EXPIRED: set(),
    }

    order_number = models.UUIDField(default=uuid4, unique=True, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='orders',
    )
    delivery_address = models.ForeignKey(
        'addresses.Address',
        on_delete=models.SET_NULL,
        related_name='orders',
        null=True,
        blank=True,
    )
    customer_name_snapshot = models.CharField(max_length=150)
    customer_mobile_snapshot = models.CharField(max_length=20)
    delivery_address_line_1_snapshot = models.CharField(max_length=255)
    delivery_address_line_2_snapshot = models.CharField(max_length=255, blank=True)
    delivery_city_snapshot = models.CharField(max_length=100)
    delivery_state_snapshot = models.CharField(max_length=100)
    delivery_postal_code_snapshot = models.CharField(max_length=20)
    delivery_country_snapshot = models.CharField(max_length=100)
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
    )
    payment_method = models.CharField(max_length=12, choices=PaymentMethod.choices)
    payment_status = models.CharField(max_length=24, choices=PaymentStatus.choices)
    currency = models.CharField(max_length=3, default='INR')
    items_subtotal_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    shipping_amount_inclusive = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    coupon_discount_inclusive = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'))
    coupon_code_snapshot = models.CharField(max_length=64, blank=True)
    wallet_amount_inclusive = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal('0.00'))
    payable_total_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    checkout_idempotency_key = models.UUIDField(null=True, blank=True, editable=False)
    checkout_request_fingerprint = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        editable=False,
    )
    checkout_intent = models.OneToOneField(
        'checkout.CheckoutIntent', on_delete=models.PROTECT, related_name='order',
        null=True, blank=True,
    )
    cancellation_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)
    out_for_delivery_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    expired_at = models.DateTimeField(null=True, blank=True)
    cod_collected_at = models.DateTimeField(null=True, blank=True)
    cod_collected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='cod_collections',
        null=True,
        blank=True,
    )
    cod_collection_idempotency_key = models.UUIDField(
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )
    payment_verification_reference = models.CharField(
        max_length=128,
        unique=True,
        null=True,
        blank=True,
        editable=False,
    )
    payment_verified_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = OrderQuerySet.as_manager()

    class Meta:
        db_table = 'catalog_order'
        ordering = ('-created_at', '-id')
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    items_subtotal_inclusive__gte=Decimal('0.00'),
                    shipping_amount_inclusive__gte=Decimal('0.00'),
                    coupon_discount_inclusive__gte=Decimal('0.00'),
                    wallet_amount_inclusive__gte=Decimal('0.00'),
                    payable_total_inclusive__gte=Decimal('0.00'),
                ),
                name='catalog_order_amounts_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(
                    payable_total_inclusive=(
                        models.F('items_subtotal_inclusive')
                        + models.F('shipping_amount_inclusive')
                        - models.F('coupon_discount_inclusive')
                        - models.F('wallet_amount_inclusive')
                    ),
                ),
                name='catalog_order_total_matches_parts',
            ),
            models.UniqueConstraint(
                fields=('customer', 'checkout_idempotency_key'),
                name='orders_customer_checkout_key_uniq',
            ),
            models.CheckConstraint(
                condition=(
                    Q(checkout_idempotency_key__isnull=True, checkout_request_fingerprint__isnull=True)
                    | Q(checkout_idempotency_key__isnull=False, checkout_request_fingerprint__isnull=False)
                ),
                name='orders_checkout_key_fingerprint_pair',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='cod')
                    | Q(payable_total_inclusive__lte=MAX_COD_ORDER_TOTAL)
                ),
                name='catalog_order_cod_total_limit',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status='cancelled')
                    | Q(cancellation_reason__regex=r'\S')
                ),
                name='catalog_order_cancel_reason_required',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status__in=[
                            'confirmed', 'processing', 'shipped',
                            'out_for_delivery', 'delivered',
                        ],
                        confirmed_at__isnull=False,
                    )
                    | Q(
                        status__in=['pending_payment', 'expired'],
                        confirmed_at__isnull=True,
                    )
                    | Q(status='cancelled')
                ),
                name='catalog_order_confirmed_at_consistent',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='cod')
                    | Q(
                        status__in=[
                            'confirmed', 'processing', 'shipped',
                            'out_for_delivery', 'delivered', 'cancelled',
                        ],
                        confirmed_at__isnull=False,
                    )
                ),
                name='catalog_order_cod_confirmed',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='catalog_order_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=[
                    'pending_payment', 'confirmed',
                    'processing', 'shipped', 'out_for_delivery', 'delivered',
                    'cancelled', 'expired',
                ]),
                name='catalog_order_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(payment_method__in=['razorpay', 'cod', 'wallet']),
                name='catalog_order_payment_method_valid',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='razorpay', payment_status='pending')
                    | Q(status__in=['pending_payment', 'cancelled', 'expired'])
                ),
                name='catalog_order_online_unpaid_status',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(payment_method='razorpay')
                    | (
                        Q(
                            status__in=['pending_payment', 'expired', 'cancelled'],
                            payment_status__in=['pending', 'authorized', 'failed', 'refund_pending', 'refunded'],
                        )
                        | Q(
                            status__in=[
                                'confirmed', 'processing', 'shipped',
                                'out_for_delivery', 'delivered', 'cancelled',
                            ],
                            payment_status__in=[
                                'paid', 'refund_pending', 'partially_refunded', 'refunded',
                            ],
                            payment_verification_reference__isnull=False,
                            payment_verified_at__isnull=False,
                        )
                    )
                ),
                name='catalog_order_online_payment_state',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        payment_method='razorpay',
                        payment_status__in=[
                            'paid', 'refund_pending', 'partially_refunded', 'refunded',
                        ],
                        payment_verification_reference__isnull=False,
                        payment_verified_at__isnull=False,
                    )
                    | Q(
                        payment_method='razorpay',
                        payment_status__in=['pending', 'authorized', 'failed'],
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                    | Q(
                        payment_method='cod',
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                    | Q(
                        payment_method='wallet',
                        payment_status__in=[
                            'paid', 'partially_refunded', 'refunded',
                        ],
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                ),
                name='catalog_order_payment_verification_consistent',
            ),
            models.CheckConstraint(
                condition=Q(payment_status__in=[
                    'pending', 'authorized', 'paid', 'failed',
                    'refund_pending', 'partially_refunded', 'refunded',
                ]),
                name='catalog_order_payment_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        payment_method='razorpay',
                        cod_collected_at__isnull=True,
                        cod_collected_by__isnull=True,
                        cod_collection_idempotency_key__isnull=True,
                    )
                    | Q(
                        payment_method='cod',
                        payment_status='pending',
                        cod_collected_at__isnull=True,
                        cod_collected_by__isnull=True,
                        cod_collection_idempotency_key__isnull=True,
                    )
                    | Q(
                        payment_method='cod',
                        payment_status__in=[
                            'paid', 'refund_pending', 'partially_refunded', 'refunded',
                        ],
                        cod_collected_at__isnull=False,
                        cod_collected_by__isnull=False,
                        cod_collection_idempotency_key__isnull=False,
                    )
                    | Q(
                        payment_method='wallet',
                        cod_collected_at__isnull=True,
                        cod_collected_by__isnull=True,
                        cod_collection_idempotency_key__isnull=True,
                    )
                ),
                name='catalog_order_cod_collection_consistent',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(customer_name_snapshot='')
                    & ~Q(customer_mobile_snapshot='')
                    & ~Q(delivery_address_line_1_snapshot='')
                    & ~Q(delivery_city_snapshot='')
                    & ~Q(delivery_state_snapshot='')
                    & ~Q(delivery_postal_code_snapshot='')
                    & ~Q(delivery_country_snapshot='')
                ),
                name='catalog_order_snapshots_required',
            ),
        ]
        indexes = [
            models.Index(fields=('customer', '-created_at'), name='cat_order_cust_created_idx'),
            models.Index(fields=('status', 'created_at'), name='cat_order_status_created_idx'),
        ]

    def __str__(self):
        return str(self.order_number)

    def clean(self):
        super().clean()
        errors = {}
        required_snapshots = {
            'customer_name_snapshot': self.customer_name_snapshot,
            'customer_mobile_snapshot': self.customer_mobile_snapshot,
            'delivery_address_line_1_snapshot': self.delivery_address_line_1_snapshot,
            'delivery_city_snapshot': self.delivery_city_snapshot,
            'delivery_state_snapshot': self.delivery_state_snapshot,
            'delivery_postal_code_snapshot': self.delivery_postal_code_snapshot,
            'delivery_country_snapshot': self.delivery_country_snapshot,
        }
        for field, value in required_snapshots.items():
            if not (value or '').strip():
                errors[field] = 'This order snapshot is required.'

        if getattr(self, '_intent_snapshot_authorized', False):
            if self.delivery_address_id and self.delivery_address.user_id != self.customer_id:
                errors['delivery_address'] = 'The saved address must belong to the order customer.'
        elif self.delivery_address_id and self.customer_id:
            if self.delivery_address.user_id != self.customer_id:
                errors['delivery_address'] = 'The selected address must belong to the order customer.'
            else:
                address_snapshot_fields = {
                    'customer_name_snapshot': self.delivery_address.full_name,
                    'customer_mobile_snapshot': self.delivery_address.phone_number,
                    'delivery_address_line_1_snapshot': self.delivery_address.address_line_1,
                    'delivery_address_line_2_snapshot': self.delivery_address.address_line_2,
                    'delivery_city_snapshot': self.delivery_address.city,
                    'delivery_state_snapshot': self.delivery_address.state,
                    'delivery_postal_code_snapshot': self.delivery_address.postal_code,
                    'delivery_country_snapshot': self.delivery_address.country,
                }
                for field, source_value in address_snapshot_fields.items():
                    if getattr(self, field) != source_value:
                        errors[field] = 'This snapshot must match the selected saved address.'
        elif self._state.adding and not getattr(self, '_intent_snapshot_authorized', False):
            errors['delivery_address'] = 'A saved delivery address is required when creating an order.'

        if self._state.adding:
            expected_status = (
                self.Status.CONFIRMED
                if (
                    self.payment_method in {self.PaymentMethod.COD, self.PaymentMethod.WALLET}
                    or (
                        self.payment_method == self.PaymentMethod.RAZORPAY
                        and getattr(self, '_verified_intent_creation_authorized', False)
                    )
                )
                else self.Status.PENDING_PAYMENT
            )
            if self.status != expected_status:
                errors['status'] = 'New orders must use their payment-method creation status.'
        if self._state.adding and self.customer_id:
            if (
                self.customer.role != 'customer'
                or not self.customer.is_active
                or self.customer.is_blocked
            ):
                errors['customer'] = 'Only an active, unblocked customer can own a new order.'
        confirmed_statuses = {
            self.Status.CONFIRMED,
            self.Status.PROCESSING,
            self.Status.SHIPPED,
            self.Status.OUT_FOR_DELIVERY,
            self.Status.DELIVERED,
        }
        if self.status in confirmed_statuses and self.confirmed_at is None:
            errors['confirmed_at'] = 'Confirmed orders must have a confirmation timestamp.'
        if self.status in {self.Status.PENDING_PAYMENT, self.Status.EXPIRED} and self.confirmed_at is not None:
            errors['confirmed_at'] = 'Pending and expired orders cannot have a confirmation timestamp.'
        if self.status == self.Status.CANCELLED and not (self.cancellation_reason or '').strip():
            errors['cancellation_reason'] = 'A cancellation reason is required.'
        if self.payment_method == self.PaymentMethod.COD and self._state.adding:
            if not getattr(self, '_cod_snapshot_creation_authorized', False):
                errors['payment_method'] = 'COD orders must be created together with their item snapshots.'
        if self.payment_method == self.PaymentMethod.RAZORPAY and self.status != self.Status.PENDING_PAYMENT:
            if self._state.adding and not getattr(self, '_verified_intent_creation_authorized', False):
                errors['status'] = 'New Razorpay orders must await payment.'
        if self.payment_method == self.PaymentMethod.COD:
            if (
                self.payable_total_inclusive is not None
                and self.payable_total_inclusive > MAX_COD_ORDER_TOTAL
            ):
                errors['payment_method'] = 'COD is available only up to ₹10,000.'
            if self._state.adding and self.payment_status != self.PaymentStatus.PENDING:
                errors['payment_status'] = 'COD payment must remain pending until collection is recorded.'
        if (
            self.payment_method == self.PaymentMethod.RAZORPAY
            and self._state.adding
            and self.payment_status != self.PaymentStatus.PENDING
            and not (
                getattr(self, '_verified_intent_creation_authorized', False)
                and self.payment_status == self.PaymentStatus.PAID
                and self.payment_verification_reference
                and self.payment_verified_at
            )
        ):
            errors['payment_status'] = 'New Razorpay orders must remain pending until payment is verified.'
        if self.payment_method == self.PaymentMethod.WALLET and self._state.adding:
            if self.payment_status != self.PaymentStatus.PAID or self.payable_total_inclusive != Decimal('0.00'):
                errors['payment_status'] = 'Fully wallet-paid orders must be paid and have no remaining balance.'
            if self.wallet_amount_inclusive <= Decimal('0.00'):
                errors['wallet_amount_inclusive'] = 'Wallet-paid orders require a positive wallet contribution.'
        if self.payment_method == self.PaymentMethod.COD:
            collected_states = {
                self.PaymentStatus.PAID,
                self.PaymentStatus.REFUND_PENDING,
                self.PaymentStatus.PARTIALLY_REFUNDED,
                self.PaymentStatus.REFUNDED,
            }
            if self.payment_status == self.PaymentStatus.PENDING:
                if any((self.cod_collected_at, self.cod_collected_by_id, self.cod_collection_idempotency_key)):
                    errors['payment_status'] = 'Pending COD payment cannot have collection details.'
            elif self.payment_status in collected_states:
                if not all((self.cod_collected_at, self.cod_collected_by_id, self.cod_collection_idempotency_key)):
                    errors['payment_status'] = 'Collected COD payment requires its audit details.'
            else:
                errors['payment_status'] = 'This payment status is not valid for a COD order.'
        elif any((self.cod_collected_at, self.cod_collected_by_id, self.cod_collection_idempotency_key)):
            errors['payment_method'] = 'COD collection details cannot be set on an online order.'
        if self.payment_method == self.PaymentMethod.RAZORPAY:
            verified_states = {
                self.PaymentStatus.PAID,
                self.PaymentStatus.REFUND_PENDING,
                self.PaymentStatus.PARTIALLY_REFUNDED,
                self.PaymentStatus.REFUNDED,
            }
            if self.payment_status in verified_states and not all((
                self.payment_verification_reference,
                self.payment_verified_at,
            )):
                errors['payment_status'] = 'Verified online payment requires its provider reference and timestamp.'
            if self.payment_status in {
                self.PaymentStatus.PENDING,
                self.PaymentStatus.AUTHORIZED,
                self.PaymentStatus.FAILED,
            } and any((self.payment_verification_reference, self.payment_verified_at)):
                errors['payment_status'] = 'Unverified online payment cannot have verification details.'
        if errors:
            raise ValidationError(errors)

    def _validate_item_snapshot_total(self):
        if not self.pk:
            raise ValidationError('An order must be saved before its items can be validated.')
        item_rows = list(self.items.values_list('line_total_inclusive', flat=True))
        if not item_rows:
            raise ValidationError({'items': 'An order must contain at least one item.'})
        if sum(item_rows, Decimal('0.00')) != self.items_subtotal_inclusive:
            raise ValidationError({
                'items_subtotal_inclusive': 'The subtotal must equal the order item snapshots.'
            })

    def _is_cod_snapshot_creation(self):
        return (
            self.payment_method == self.PaymentMethod.COD
            and self.status == self.Status.CONFIRMED
            and self.confirmed_at is not None
            and self.payment_status == self.PaymentStatus.PENDING
            and not self.status_history.exists()
        )

    def save(self, *args, **kwargs):
        creating = self._state.adding
        using = kwargs.get('using') or self._state.db or 'default'
        with transaction.atomic(using=using):
            if creating:
                customer_model = self._meta.get_field('customer').remote_field.model
                self.customer = customer_model._base_manager.using(using).select_for_update().get(
                    pk=self.customer_id,
                )
                if self.delivery_address_id:
                    address_model = self._meta.get_field('delivery_address').remote_field.model
                    self.delivery_address = address_model._base_manager.using(using).select_for_update().get(
                        pk=self.delivery_address_id,
                    )
            if self.pk:
                stored = type(self)._base_manager.using(using).select_for_update().filter(
                    pk=self.pk,
                ).first()
                if stored:
                    immutable_fields = OrderQuerySet.SNAPSHOT_FIELDS | {
                        'payment_status',
                        'status',
                        'cancellation_reason',
                        'confirmed_at',
                        'shipped_at',
                        'out_for_delivery_at',
                        'delivered_at',
                        'cancelled_at',
                        'expired_at',
                        'cod_collected_at',
                        'cod_collected_by_id',
                        'cod_collection_idempotency_key',
                        'payment_verification_reference',
                        'payment_verified_at',
                    }
                    if any(
                        getattr(stored, field) != getattr(self, field)
                        for field in immutable_fields
                    ):
                        raise ValidationError(
                            'Persisted order snapshots and lifecycle fields must use controlled transitions.'
                        )
                    if (
                        stored.delivery_address_id != self.delivery_address_id
                        and self.delivery_address_id is not None
                    ):
                        raise ValidationError('The source address cannot be replaced after order creation.')
            self.full_clean()
            result = super().save(*args, **kwargs)
            if creating and not getattr(self, '_defer_creation_history', False):
                initial_history = OrderStatusHistory(
                    order=self,
                    previous_status=None,
                    new_status=self.status,
                    actor=self.customer,
                    actor_type=OrderStatusHistory.ActorType.CUSTOMER,
                    reason_code='order_created',
                )
                initial_history._order_transition_authorized = True
                initial_history.save(using=using)
        return result

    def record_cod_collection(self, *, actor, idempotency_key):
        """Record an Admin-verified COD collection once, with its audit identity."""
        if not idempotency_key:
            raise ValidationError({'idempotency_key': 'An idempotency key is required.'})
        if actor is None:
            raise ValidationError({'actor': 'An authorized Admin must record COD collection.'})

        using = self._state.db or 'default'
        with transaction.atomic(using=using):
            order = type(self)._base_manager.using(using).select_for_update().get(pk=self.pk)
            user_model = self._meta.get_field('cod_collected_by').remote_field.model
            locked_actor = user_model._base_manager.using(using).select_for_update().get(pk=actor.pk)
            if (
                locked_actor.role != 'admin'
                or not locked_actor.is_active
                or locked_actor.is_blocked
            ):
                raise ValidationError({'actor': 'Only an active, unblocked Admin may record collection.'})

            if order.cod_collection_idempotency_key is not None:
                if (
                    order.cod_collection_idempotency_key == idempotency_key
                    and order.cod_collected_by_id == locked_actor.pk
                ):
                    return order
                raise ValidationError({'idempotency_key': 'COD collection was already recorded.'})
            if type(self)._base_manager.using(using).filter(
                cod_collection_idempotency_key=idempotency_key,
            ).exists():
                raise ValidationError({'idempotency_key': 'This key was used for another collection.'})
            if order.payment_method != self.PaymentMethod.COD:
                raise ValidationError({'payment_method': 'Collection recording is only for COD orders.'})
            if order.payment_status != self.PaymentStatus.PENDING:
                raise ValidationError({'payment_status': 'This COD payment is not awaiting collection.'})
            if order.status not in {self.Status.OUT_FOR_DELIVERY, self.Status.DELIVERED}:
                raise ValidationError({'status': 'COD collection can be recorded only at delivery.'})

            now = timezone.now()
            type(self)._base_manager.using(using).filter(pk=order.pk).update(
                payment_status=self.PaymentStatus.PAID,
                cod_collected_at=now,
                cod_collected_by=locked_actor,
                cod_collection_idempotency_key=idempotency_key,
                updated_at=now,
            )
            order.refresh_from_db(using=using)
            return order

    def transition_to(
        self,
        new_status,
        *,
        actor=None,
        reason='',
        idempotency_key=None,
        source='system',
        payment_status=None,
    ):
        """Apply a controlled, audited order status transition atomically."""
        if not idempotency_key:
            raise ValidationError({'idempotency_key': 'An idempotency key is required.'})
        reason = (reason or '').strip()
        using = self._state.db or 'default'

        with transaction.atomic(using=using):
            order = type(self)._base_manager.using(using).select_for_update().get(pk=self.pk)
            previous_status = order.status
            actor_type = source
            if actor is not None:
                if actor.role == 'customer':
                    actor_type = OrderStatusHistory.ActorType.CUSTOMER
                    if (
                        actor.pk != order.customer_id
                        or not actor.is_active
                        or actor.is_blocked
                        or new_status != self.Status.CANCELLED
                    ):
                        raise ValidationError('Customers may only cancel their own pre-shipment orders.')
                elif actor.role == 'admin' and actor.is_active and not actor.is_blocked:
                    actor_type = OrderStatusHistory.ActorType.ADMIN
                else:
                    raise ValidationError('The actor cannot change order status.')
            elif source not in {
                OrderStatusHistory.ActorType.SYSTEM,
                OrderStatusHistory.ActorType.PROVIDER,
            }:
                raise ValidationError({'source': 'Invalid system transition source.'})

            existing = OrderStatusHistory.objects.using(using).filter(
                idempotency_key=idempotency_key,
            ).first()
            if existing:
                if (
                    existing.order_id == order.pk
                    and existing.new_status == new_status
                    and existing.actor_id == getattr(actor, 'pk', None)
                    and existing.actor_type == actor_type
                    and existing.reason == reason
                    and existing.requested_payment_status == payment_status
                ):
                    return order
                raise ValidationError({'idempotency_key': 'This key conflicts with the original transition request.'})

            if new_status not in self.TRANSITIONS.get(previous_status, set()):
                raise ValidationError({
                    'status': f'Transition from {previous_status} to {new_status} is not allowed.'
                })
            if (
                order.payment_method == self.PaymentMethod.RAZORPAY
                and order.payment_status == self.PaymentStatus.PENDING
                and new_status == self.Status.CONFIRMED
            ):
                raise ValidationError({
                    'status': 'An online order requires verified payment before confirmation.'
                })
            if new_status == self.Status.CANCELLED and not reason:
                raise ValidationError({'reason': 'A cancellation reason is required.'})
            if actor_type == OrderStatusHistory.ActorType.CUSTOMER and previous_status not in {
                self.Status.PENDING_PAYMENT,
                self.Status.CONFIRMED,
                self.Status.PROCESSING,
            }:
                raise ValidationError('Customer cancellation is unavailable after shipment handoff.')
            if actor_type == OrderStatusHistory.ActorType.CUSTOMER and new_status == self.Status.CANCELLED:
                placement_date = timezone.localdate(order.created_at)
                today = timezone.localdate()
                if not 0 <= (today - placement_date).days <= 6:
                    raise ValidationError({
                        'status': 'Customer cancellation is available within seven calendar days of order placement.'
                    })
            if actor_type == OrderStatusHistory.ActorType.SYSTEM:
                raise ValidationError('System order transitions require an explicit audited operation.')
            if actor_type == OrderStatusHistory.ActorType.PROVIDER:
                raise ValidationError('Online confirmation requires the verified payment flow, which is not implemented yet.')
            if payment_status is not None:
                raise ValidationError('Payment status can only change through a verified payment operation.')

            now = timezone.now()
            update_values = {'status': new_status, 'updated_at': now}
            if payment_status is not None:
                update_values['payment_status'] = payment_status
            if new_status == self.Status.CONFIRMED:
                update_values['confirmed_at'] = now
            elif new_status == self.Status.SHIPPED:
                update_values['shipped_at'] = now
            elif new_status == self.Status.OUT_FOR_DELIVERY:
                update_values['out_for_delivery_at'] = now
            elif new_status == self.Status.DELIVERED:
                update_values['delivered_at'] = now
            elif new_status == self.Status.CANCELLED:
                update_values['cancelled_at'] = now
                update_values['cancellation_reason'] = reason
            if new_status == self.Status.CONFIRMED:
                order._validate_item_snapshot_total()
            if new_status == self.Status.CANCELLED:
                from apps.inventory.services import restore_or_release_order_inventory_locked

                restore_or_release_order_inventory_locked(
                    order=order,
                    actor=actor,
                    reason=reason,
                    idempotency_key=idempotency_key,
                    using=using,
                )
            type(self)._base_manager.using(using).filter(pk=order.pk).update(**update_values)
            order.refresh_from_db(using=using)
            if new_status == self.Status.CANCELLED:
                if actor_type == OrderStatusHistory.ActorType.CUSTOMER:
                    if order.payment_method in {self.PaymentMethod.RAZORPAY, self.PaymentMethod.WALLET}:
                        from apps.orders.services import credit_pre_shipment_cancellation_refund_locked

                        credit_pre_shipment_cancellation_refund_locked(order=order, using=using)
                elif order.payment_method == self.PaymentMethod.RAZORPAY:
                    from apps.returns_refunds.services import create_customer_refund_request_locked

                    create_customer_refund_request_locked(
                        order=order,
                        actor=actor,
                        source=actor_type,
                        reason=reason,
                        idempotency_key=idempotency_key,
                        using=using,
                    )
            history = OrderStatusHistory(
                order=order,
                previous_status=previous_status,
                new_status=new_status,
                actor=actor,
                actor_type=actor_type,
                reason_code=f'order_{new_status}',
                reason=reason,
                requested_payment_status=payment_status,
                idempotency_key=idempotency_key,
            )
            history._order_transition_authorized = True
            history.save(using=using)
            return order

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Orders are retained as historical records and cannot be deleted.')


class OrderItemQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Order item snapshots must be updated through model validation.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Order items must be saved individually with their order lock.')

    def delete(self):
        order_ids = sorted(set(self.values_list('order_id', flat=True)))
        using = self.db
        with transaction.atomic(using=using):
            locked_orders = list(
                Order._base_manager.using(using).select_for_update()
                .filter(pk__in=order_ids).order_by('pk')
            )
            if any(order.confirmed_at is not None for order in locked_orders):
                raise ValidationError('Confirmed order item snapshots cannot be deleted.')
            return super().delete()


class OrderItem(models.Model):
    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='items',
    )
    product = models.ForeignKey(
        'catalog.Product',
        on_delete=models.PROTECT,
        related_name='order_items',
    )
    product_name_snapshot = models.CharField(max_length=200)
    original_unit_price_inclusive = models.DecimalField(max_digits=12, decimal_places=2)
    discount_percentage_snapshot = models.DecimalField(max_digits=5, decimal_places=2)
    offer_discount_inclusive_snapshot = models.DecimalField(
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
        max_digits=12,
    )
    offer_id_snapshot = models.PositiveBigIntegerField(
        blank=True,
        editable=False,
        null=True,
    )
    offer_name_snapshot = models.CharField(
        blank=True,
        editable=False,
        max_length=120,
    )
    unit_price_inclusive = models.DecimalField(max_digits=12, decimal_places=2)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_CART_ITEM_QUANTITY)],
    )
    line_total_inclusive = models.DecimalField(max_digits=16, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrderItemQuerySet.as_manager()

    class Meta:
        db_table = 'catalog_orderitem'
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(
                fields=('order', 'product'),
                name='catalog_orderitem_order_product_uniq',
            ),
            models.CheckConstraint(
                condition=(
                    Q(quantity__gt=0)
                    & Q(quantity__lte=MAX_CART_ITEM_QUANTITY)
                ),
                name='catalog_orderitem_quantity_range',
            ),
            models.CheckConstraint(
                condition=Q(original_unit_price_inclusive__gt=Decimal('0.00')),
                name='cat_oi_orig_price_pos',
            ),
            models.CheckConstraint(
                condition=(
                    Q(discount_percentage_snapshot__gte=Decimal('0.00'))
                    & Q(discount_percentage_snapshot__lte=Decimal('99.00'))
                ),
                name='cat_oi_discount_range',
            ),
            models.CheckConstraint(
                condition=Q(unit_price_inclusive__gt=Decimal('0.00')),
                name='catalog_orderitem_unit_price_positive',
            ),
            models.CheckConstraint(
                condition=Q(
                    line_total_inclusive=(
                        models.F('unit_price_inclusive') * models.F('quantity')
                    ),
                ),
                name='catalog_orderitem_total_matches_qty',
            ),
            models.CheckConstraint(
                condition=~Q(product_name_snapshot=''),
                name='catalog_orderitem_name_nonempty',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        from apps.products.models import Product

        if not (self.product_name_snapshot or '').strip():
            errors['product_name_snapshot'] = 'The product name snapshot is required.'
        if self.quantity and self.quantity > MAX_CART_ITEM_QUANTITY:
            errors['quantity'] = f'Quantity cannot exceed {MAX_CART_ITEM_QUANTITY}.'
        if self.unit_price_inclusive is not None and self.quantity:
            expected_total = self.unit_price_inclusive * self.quantity
            if self.line_total_inclusive != expected_total:
                errors['line_total_inclusive'] = 'The line total must equal unit price times quantity.'
        if self.offer_discount_inclusive_snapshot is not None and self.offer_discount_inclusive_snapshot < Decimal('0.00'):
            errors['offer_discount_inclusive_snapshot'] = 'Offer discount snapshot cannot be negative.'
        if (
            self.original_unit_price_inclusive is not None
            and self.discount_percentage_snapshot is not None
            and self.quantity
        ):
            from apps.products.pricing import calculate_product_price

            try:
                base_selling_price = calculate_product_price(
                    self.original_unit_price_inclusive,
                    self.discount_percentage_snapshot,
                ).selling_price
            except ValueError:
                errors['discount_percentage_snapshot'] = 'The price snapshot contains an invalid discount.'
            else:
                offer_discount_line = self.offer_discount_inclusive_snapshot or Decimal('0.00')
                if offer_discount_line < Decimal('0.00'):
                    errors['offer_discount_inclusive_snapshot'] = 'Offer discount snapshot cannot be negative.'
                else:
                    expected_line_total = (base_selling_price * self.quantity) - offer_discount_line
                    if expected_line_total <= Decimal('0.00'):
                        errors['offer_discount_inclusive_snapshot'] = (
                            'Offer discount cannot reduce line total to zero or below.'
                        )
                    elif self.line_total_inclusive != expected_line_total:
                        errors['unit_price_inclusive'] = (
                            'The charged price must match the immutable price and discount snapshots.'
                        )
        if self._state.adding and self.product_id and self.quantity:
            product_snapshot = Product.objects.filter(pk=self.product_id).values(
                'maximum_quantity_per_customer', 'name',
            ).first()
            if product_snapshot:
                if self.quantity > product_snapshot['maximum_quantity_per_customer']:
                    errors['quantity'] = 'Quantity exceeds the product limit for one customer.'
                if self.product_name_snapshot != product_snapshot['name']:
                    errors['product_name_snapshot'] = 'The name must match the current product.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        creating = self._state.adding
        from apps.products.models import Product

        with transaction.atomic(using=using):
            old_item = None
            if self.pk:
                old_item = type(self)._base_manager.using(using).filter(pk=self.pk).values(
                    'order_id', 'product_id',
                ).first()
                if old_item and old_item['order_id'] != self.order_id:
                    raise ValidationError('An order item cannot be moved to a different order.')
                if old_item and old_item['product_id'] != self.product_id:
                    raise ValidationError('An order item cannot be changed to a different product.')

            order = Order._base_manager.using(using).select_for_update().get(pk=self.order_id)
            is_cod_snapshot_creation = order._is_cod_snapshot_creation()
            is_verified_intent_snapshot_creation = (
                creating
                and bool(order.checkout_intent_id)
                and order.status == Order.Status.CONFIRMED
                and order.payment_status == Order.PaymentStatus.PAID
                and getattr(self, '_verified_intent_snapshot_authorized', False)
            )
            if (
                order.confirmed_at is not None
                and not is_cod_snapshot_creation
                and not is_verified_intent_snapshot_creation
            ) or (
                order.status != Order.Status.PENDING_PAYMENT
                and not is_cod_snapshot_creation
                and not is_verified_intent_snapshot_creation
            ):
                raise ValidationError('Order items cannot change after order confirmation.')
            if not creating:
                type(self)._base_manager.using(using).select_for_update().get(pk=self.pk)
            Product._base_manager.using(using).select_for_update().get(pk=self.product_id)
            self.full_clean()
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        using = using or self._state.db or 'default'
        with transaction.atomic(using=using):
            order = Order._base_manager.using(using).select_for_update().get(pk=self.order_id)
            if order.confirmed_at is not None or order.status not in {
                Order.Status.PENDING_PAYMENT,
            }:
                raise ValidationError('Confirmed order item snapshots cannot be deleted.')
            return super().delete(using=using, keep_parents=keep_parents)

    def __str__(self):
        return f'{self.quantity} x {self.product_name_snapshot}'

class OrderStatusHistoryQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Order status history is append-only.')

    def delete(self):
        raise ValidationError('Order status history is append-only.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Order status history must be appended through individual saves.')


class OrderStatusHistory(models.Model):
    class ActorType(models.TextChoices):
        CUSTOMER = 'customer', 'Customer'
        ADMIN = 'admin', 'Admin'
        SYSTEM = 'system', 'System'
        PROVIDER = 'provider', 'Payment provider'

    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name='status_history',
    )
    previous_status = models.CharField(
        max_length=32,
        choices=Order.Status.choices,
        null=True,
        blank=True,
    )
    new_status = models.CharField(max_length=32, choices=Order.Status.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='order_status_changes',
        null=True,
        blank=True,
    )
    actor_type = models.CharField(max_length=12, choices=ActorType.choices)
    reason_code = models.CharField(max_length=80)
    reason = models.TextField(blank=True)
    requested_payment_status = models.CharField(
        max_length=24,
        choices=Order.PaymentStatus.choices,
        null=True,
        blank=True,
    )
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrderStatusHistoryQuerySet.as_manager()

    class Meta:
        db_table = 'catalog_orderstatushistory'
        ordering = ('created_at', 'id')
        indexes = [
            models.Index(fields=('order', 'created_at'), name='cat_orderhist_order_time_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    ~Q(new_status=Order.Status.CANCELLED)
                    | Q(reason__regex=r'\S')
                ),
                name='catalog_orderhistory_cancel_reason',
            ),
            models.CheckConstraint(
                condition=(
                    Q(requested_payment_status__isnull=True)
                    | Q(requested_payment_status__in=[
                        value for value, _ in Order.PaymentStatus.choices
                    ])
                ),
                name='catalog_orderhistory_payment_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(new_status__in=[value for value, _ in Order.Status.choices]),
                name='catalog_orderhistory_new_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(previous_status__isnull=True)
                    | Q(previous_status__in=[value for value, _ in Order.Status.choices])
                ),
                name='catalog_orderhistory_previous_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(actor_type__in=['customer', 'admin', 'system', 'provider']),
                name='catalog_orderhistory_actor_type_valid',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(actor_type__in=('system', 'provider'))
                    | Q(actor__isnull=True)
                ),
                name='catalog_orderhistory_system_no_actor',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(actor_type__in=('customer', 'admin'))
                    | Q(actor__isnull=False)
                ),
                name='catalog_orderhistory_user_has_actor',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.new_status == Order.Status.CANCELLED and not (self.reason or '').strip():
            errors['reason'] = 'A cancellation reason is required.'
        if self.actor_type == self.ActorType.SYSTEM and self.actor_id is not None:
            errors['actor'] = 'System-generated transitions must not have a user actor.'
        if (
            self.actor_type == self.ActorType.CUSTOMER
            and self.actor_id is not None
            and self.order_id
        ):
            if self.actor.role != 'customer' or self.actor_id != self.order.customer_id:
                errors['actor'] = 'Customer history must belong to the order customer.'
        if self.actor_type == self.ActorType.ADMIN and self.actor_id is not None:
            if self.actor.role != 'admin' or not self.actor.is_active or self.actor.is_blocked:
                errors['actor'] = 'Admin history requires an active, unblocked admin.'
        if errors:
            raise ValidationError(errors)

        if self.order_id and self.new_status != self.order.status:
            raise ValidationError({'new_status': 'History must match the current order status.'})
        previous = type(self).objects.filter(order_id=self.order_id).order_by(
            '-created_at', '-id',
        ).first()
        if previous is None:
            if self.previous_status is not None:
                raise ValidationError({'previous_status': 'Initial history must not have a previous status.'})
        elif previous.new_status != self.previous_status:
            raise ValidationError({'previous_status': 'History does not continue the previous status.'})
        elif self.new_status not in Order.TRANSITIONS.get(self.previous_status, set()):
            raise ValidationError({'new_status': 'This order status transition is not allowed.'})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Order status history is append-only.')
        if not getattr(self, '_order_transition_authorized', False):
            raise ValidationError('Status history must be written through an order transition.')
        using = kwargs.get('using') or self._state.db or 'default'
        with transaction.atomic(using=using):
            Order._base_manager.using(using).select_for_update().get(pk=self.order_id)
            self.full_clean()
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Order status history is append-only.')

    def __str__(self):
        return f'Order {self.order_id}: {self.previous_status} → {self.new_status}'


