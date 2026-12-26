from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

class PaymentAttempt(models.Model):
    """A durable record of one customer-facing attempt to pay an online order."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        AUTHORIZED = 'authorized', 'Authorized'
        FAILED = 'failed', 'Failed'
        CAPTURED = 'captured', 'Captured'

    order = models.ForeignKey(
        'orders.Order',
        on_delete=models.PROTECT,
        related_name='payment_attempts',
        null=True,
        blank=True,
    )
    checkout_intent = models.ForeignKey(
        'checkout.CheckoutIntent', on_delete=models.PROTECT,
        related_name='payment_attempts', null=True, blank=True,
    )
    provider = models.CharField(max_length=24, default='razorpay')
    attempt_number = models.PositiveSmallIntegerField()
    provider_order_id = models.CharField(max_length=128, null=True, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'catalog_paymentattempt'
        ordering = ('order_id', 'checkout_intent_id', 'attempt_number')
        indexes = [
            models.Index(fields=('order', 'status'), name='cat_payatt_ord_stat_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(Q(order__isnull=False, checkout_intent__isnull=True)
                           | Q(order__isnull=True, checkout_intent__isnull=False)),
                name='cat_payatt_order_or_intent',
            ),
            models.UniqueConstraint(
                fields=('order', 'attempt_number'),
                name='cat_payatt_order_num_uniq',
            ),
            models.UniqueConstraint(
                fields=('checkout_intent', 'attempt_number'),
                name='cat_payatt_intent_num_uniq',
            ),
            models.UniqueConstraint(
                fields=('provider', 'provider_order_id'),
                condition=Q(provider_order_id__isnull=False),
                name='cat_payatt_provider_order_uniq',
            ),
            models.CheckConstraint(
                condition=Q(provider='razorpay'),
                name='cat_payatt_provider_valid',
            ),
            models.CheckConstraint(
                condition=Q(attempt_number__gt=0),
                name='cat_payatt_number_positive',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='cat_payatt_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='cat_payatt_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['pending', 'authorized', 'failed', 'captured']),
                name='cat_payatt_status_valid',
            ),
        ]

    def clean(self):
        super().clean()
        from apps.orders.models import Order

        if bool(self.order_id) == bool(self.checkout_intent_id):
            raise ValidationError({'order': 'A payment attempt must belong to exactly one Order or Checkout Intent.'})
        if self.order_id and self.order.payment_method != Order.PaymentMethod.RAZORPAY:
            raise ValidationError({'order': 'Payment attempts are only valid for online orders.'})
        if self.checkout_intent_id and self.checkout_intent.payment_method != 'razorpay':
            raise ValidationError({'checkout_intent': 'Razorpay attempts require a Razorpay checkout intent.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class PaymentEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Provider payment events are append-only.')

    def delete(self):
        raise ValidationError('Provider payment events are retained as financial records.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Provider payment events must be recorded individually.')


class PaymentEvent(models.Model):
    """A verified provider capture event; provider identifiers are never overwritten."""

    class ProcessingStatus(models.TextChoices):
        INVENTORY_COMMITTED = 'inventory_committed', 'Inventory committed'
        REFUND_PENDING = 'refund_pending', 'Refund pending'
        RECONCILIATION_REQUIRED = 'reconciliation_required', 'Legacy reconciliation required'
        INTENT_CAPTURED = 'intent_captured', 'Verified capture awaiting intent fulfilment'
        WALLET_CREDITED = 'wallet_credited', 'Capture credited to Wallet'

    order = models.ForeignKey(
        'orders.Order',
        on_delete=models.PROTECT,
        related_name='payment_events',
        null=True,
        blank=True,
    )
    checkout_intent = models.ForeignKey(
        'checkout.CheckoutIntent', on_delete=models.PROTECT,
        related_name='payment_events', null=True, blank=True,
    )
    attempt = models.ForeignKey(
        PaymentAttempt,
        on_delete=models.PROTECT,
        related_name='payment_events',
        null=True,
        blank=True,
    )
    provider = models.CharField(max_length=24, default='razorpay')
    provider_event_id = models.CharField(max_length=128)
    provider_capture_id = models.CharField(max_length=128)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    captured_at = models.DateTimeField()
    processing_status = models.CharField(max_length=32, choices=ProcessingStatus.choices)
    reconciliation_note = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'catalog_paymentevent'
        ordering = ('received_at', 'id')
        indexes = [
            models.Index(fields=('order', 'processing_status'), name='cat_payevt_ord_stat_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(Q(order__isnull=False, checkout_intent__isnull=True)
                           | Q(order__isnull=True, checkout_intent__isnull=False)),
                name='cat_payevt_order_or_intent',
            ),
            models.UniqueConstraint(
                fields=('provider', 'provider_event_id'),
                name='cat_payevt_provider_evt_uniq',
            ),
            models.UniqueConstraint(
                fields=('provider', 'provider_capture_id'),
                name='cat_payevt_provider_cap_uniq',
            ),
            models.CheckConstraint(
                condition=Q(provider='razorpay'),
                name='cat_payevt_provider_valid',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='cat_payevt_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='cat_payevt_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(processing_status__in=[
                    'inventory_committed', 'refund_pending', 'reconciliation_required',
                    'intent_captured', 'wallet_credited',
                ]),
                name='cat_payevt_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(processing_status='reconciliation_required')
                    | ~Q(reconciliation_note='')
                ),
                name='cat_payevt_recon_note',
            ),
        ]

    objects = PaymentEventQuerySet.as_manager()

    def clean(self):
        super().clean()
        from apps.orders.models import Order

        errors = {}
        if bool(self.order_id) == bool(self.checkout_intent_id):
            errors['order'] = 'A payment event must belong to exactly one Order or Checkout Intent.'
        if self.order_id and self.order.payment_method != Order.PaymentMethod.RAZORPAY:
            errors['order'] = 'Payment captures are only valid for online orders.'
        if self.attempt_id and self.order_id and self.attempt.order_id != self.order_id:
            errors['attempt'] = 'The payment attempt must belong to the same order.'
        if self.attempt_id and self.checkout_intent_id and self.attempt.checkout_intent_id != self.checkout_intent_id:
            errors['attempt'] = 'The payment attempt must belong to the same checkout intent.'
        if (
            self.processing_status == self.ProcessingStatus.RECONCILIATION_REQUIRED
            and not (self.reconciliation_note or '').strip()
        ):
            errors['reconciliation_note'] = 'A manual reconciliation reason is required.'
        if (
            self.processing_status not in {
                self.ProcessingStatus.RECONCILIATION_REQUIRED,
                self.ProcessingStatus.WALLET_CREDITED,
            }
            and self.reconciliation_note
        ):
            errors['reconciliation_note'] = 'Only legacy reconciliation events may have a reconciliation note.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            stored = type(self)._base_manager.using(kwargs.get('using') or self._state.db or 'default').filter(
                pk=self.pk,
            ).first()
            immutable_fields = (
                'order_id', 'checkout_intent_id', 'attempt_id', 'provider', 'provider_event_id',
                'provider_capture_id', 'amount', 'currency', 'captured_at',
                'reconciliation_note', 'received_at',
            )
            if stored and any(
                getattr(stored, field) != getattr(self, field)
                for field in immutable_fields
            ):
                raise ValidationError('Provider payment events are immutable after recording.')
            if stored and stored.processing_status != self.processing_status:
                valid_intent_resolution = (
                    stored.checkout_intent_id is not None
                    and (
                        stored.processing_status == self.ProcessingStatus.INTENT_CAPTURED
                        and self.processing_status in {
                            self.ProcessingStatus.INVENTORY_COMMITTED,
                            self.ProcessingStatus.WALLET_CREDITED,
                        }
                        or stored.processing_status == self.ProcessingStatus.RECONCILIATION_REQUIRED
                        and self.processing_status == self.ProcessingStatus.WALLET_CREDITED
                    )
                    and getattr(self, '_intent_resolution_authorized', False)
                )
                if not valid_intent_resolution:
                    raise ValidationError('Only a recorded intent capture may transition to a final outcome.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Provider payment events are retained as financial records.')


class RefundQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Refund state must use the verified refund completion service.')

    def delete(self):
        raise ValidationError('Refund records are retained as financial records.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Refund requests must be created individually.')


class Refund(models.Model):
    """A durable refund request; creating it never represents a completed refund."""

    class Status(models.TextChoices):
        REQUESTED = 'requested', 'Requested'
        PROCESSING = 'processing', 'Processing'
        SUCCEEDED = 'succeeded', 'Succeeded'
        FAILED = 'failed', 'Failed'

    class ReasonCode(models.TextChoices):
        LATE_CAPTURE = 'late_capture', 'Capture after expiry or cancellation'
        ADDITIONAL_CAPTURE = 'additional_capture', 'Additional capture'
        ORDER_CANCELLED = 'order_cancelled', 'Online order cancelled'

    order = models.ForeignKey(
        'orders.Order',
        on_delete=models.PROTECT,
        related_name='refunds',
    )
    payment_event = models.ForeignKey(
        PaymentEvent,
        on_delete=models.PROTECT,
        related_name='refunds',
    )
    provider = models.CharField(max_length=24, default='razorpay')
    provider_refund_id = models.CharField(max_length=128, null=True, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUESTED)
    reason_code = models.CharField(max_length=24, choices=ReasonCode.choices)
    reason = models.TextField(blank=True)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='requested_order_refunds',
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'catalog_refund'
        ordering = ('created_at', 'id')
        indexes = [
            models.Index(fields=('order', 'status'), name='cat_refund_ord_stat_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=('provider', 'provider_refund_id'),
                condition=Q(provider_refund_id__isnull=False),
                name='cat_refund_provider_id_uniq',
            ),
            models.CheckConstraint(
                condition=Q(provider='razorpay'),
                name='cat_refund_provider_valid',
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='cat_refund_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='cat_refund_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['requested', 'processing', 'succeeded', 'failed']),
                name='cat_refund_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(reason_code__in=['late_capture', 'additional_capture', 'order_cancelled']),
                name='cat_refund_reason_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status='succeeded',
                        completed_at__isnull=False,
                        provider_refund_id__isnull=False,
                    ) & ~Q(provider_refund_id='')
                    | (~Q(status='succeeded') & Q(completed_at__isnull=True))
                ),
                name='cat_refund_completion_valid',
            ),
        ]

    objects = RefundQuerySet.as_manager()

    def clean(self):
        super().clean()
        errors = {}
        if self.payment_event_id:
            capture_matches_order = self.order_id == self.payment_event.order_id
            if self.order_id and self.order.checkout_intent_id:
                capture_matches_order = capture_matches_order or (
                    self.payment_event.checkout_intent_id == self.order.checkout_intent_id
                )
            if not capture_matches_order:
                errors['payment_event'] = 'The refund and capture must belong to the same order or its checkout intent.'
        if self.payment_event_id and self.amount is not None and self.amount > self.payment_event.amount:
            errors['amount'] = 'A refund cannot exceed its captured payment amount.'
        if self.status == self.Status.SUCCEEDED and self.completed_at is None:
            errors['completed_at'] = 'A completed refund requires a completion timestamp.'
        if self.status == self.Status.SUCCEEDED and not self.provider_refund_id:
            errors['provider_refund_id'] = 'A completed refund requires its provider reference.'
        if self.status != self.Status.SUCCEEDED and self.completed_at is not None:
            errors['completed_at'] = 'Only a completed refund may have a completion timestamp.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self._state.adding:
            if self.status != self.Status.REQUESTED or self.provider_refund_id or self.completed_at:
                raise ValidationError('Refunds must be created as uncompleted requests.')
        else:
            stored = type(self)._base_manager.using(using).select_for_update().filter(
                pk=self.pk,
            ).first()
            if stored:
                immutable_fields = (
                    'order_id', 'payment_event_id', 'provider', 'amount',
                    'currency', 'reason_code', 'reason', 'idempotency_key',
                    'requested_by_id', 'created_at',
                )
                if any(getattr(stored, field) != getattr(self, field) for field in immutable_fields):
                    raise ValidationError('Refund request details are immutable after creation.')
                lifecycle_changed = any(
                    getattr(stored, field) != getattr(self, field)
                    for field in ('status', 'provider_refund_id', 'completed_at')
                )
                verified_completion = getattr(self, '_verified_completion_authorized', False)
                verified_failure = getattr(self, '_verified_provider_failure_authorized', False)
                if lifecycle_changed and not (verified_completion or verified_failure):
                    raise ValidationError('Refund lifecycle changes require verified provider completion.')
                valid_completion = (
                    stored.status in {self.Status.REQUESTED, self.Status.PROCESSING}
                    and self.status == self.Status.SUCCEEDED
                    and bool(self.provider_refund_id)
                    and self.completed_at is not None
                    and verified_completion
                )
                valid_failure = (
                    stored.status in {self.Status.REQUESTED, self.Status.PROCESSING}
                    and self.status == self.Status.FAILED
                    and self.completed_at is None
                    and verified_failure
                )
                if lifecycle_changed and not (valid_completion or valid_failure):
                    raise ValidationError('This refund status transition is not allowed.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Refund records are retained as financial records.')

    def __str__(self):
        return f'Refund {self.pk} for payment capture {self.payment_event_id}'


class RazorpayWebhookEventQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError('Razorpay webhook deliveries are retained for audit and recovery.')


class RazorpayWebhookEvent(models.Model):
    """Durable, normalized inbox row for an authenticated Razorpay webhook."""

    class Status(models.TextChoices):
        RECEIVED = 'received', 'Received'
        PROCESSED = 'processed', 'Processed'
        IGNORED = 'ignored', 'Ignored'
        FAILED = 'failed', 'Failed'
        RECONCILIATION_REQUIRED = 'reconciliation_required', 'Reconciliation required'

    provider_event_id = models.CharField(max_length=128, unique=True)
    event_type = models.CharField(max_length=64)
    provider_payment_id = models.CharField(max_length=128, blank=True)
    provider_order_id = models.CharField(max_length=128, blank=True)
    provider_refund_id = models.CharField(max_length=128, blank=True)
    provider_receipt = models.CharField(max_length=128, blank=True)
    amount_paise = models.PositiveBigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    payload_fingerprint = models.CharField(max_length=64)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.RECEIVED)
    processing_attempt_count = models.PositiveSmallIntegerField(default=0)
    safe_error_code = models.CharField(max_length=64, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    order = models.ForeignKey('orders.Order', on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)
    checkout_intent = models.ForeignKey(
        'checkout.CheckoutIntent', on_delete=models.PROTECT,
        related_name='razorpay_webhook_events', null=True, blank=True,
    )
    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)
    payment_event = models.ForeignKey(PaymentEvent, on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)
    refund = models.ForeignKey(Refund, on_delete=models.PROTECT, related_name='razorpay_webhook_events', null=True, blank=True)

    objects = RazorpayWebhookEventQuerySet.as_manager()

    class Meta:
        db_table = 'catalog_razorpaywebhookevent'
        ordering = ('received_at', 'id')
        indexes = [
            models.Index(fields=('status', 'received_at'), name='cat_rzw_evt_status_time_idx'),
            models.Index(fields=('provider_payment_id',), name='cat_rzw_evt_payment_idx'),
        ]
        constraints = [
            models.CheckConstraint(condition=~Q(provider_event_id=''), name='cat_rzw_evt_event_id_nonempty'),
            models.CheckConstraint(condition=~Q(event_type=''), name='cat_rzw_evt_type_nonempty'),
            models.CheckConstraint(condition=Q(status__in=['received', 'processed', 'ignored', 'failed', 'reconciliation_required']), name='cat_rzw_evt_status_valid'),
            models.CheckConstraint(
                condition=(Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=False))
                | (~Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=True)),
                name='cat_rzw_evt_proc_time_valid',
            ),
        ]

    def clean(self):
        super().clean()
        if len(self.payload_fingerprint) != 64:
            raise ValidationError({'payload_fingerprint': 'A SHA-256 payload fingerprint is required.'})
        if self.attempt_id and self.order_id and self.attempt.order_id != self.order_id:
            raise ValidationError({'attempt': 'The attempt must belong to the same order.'})
        if self.attempt_id and self.checkout_intent_id and self.attempt.checkout_intent_id != self.checkout_intent_id:
            raise ValidationError({'attempt': 'The attempt must belong to the same checkout intent.'})
        if self.payment_event_id and self.order_id and self.payment_event.order_id != self.order_id:
            raise ValidationError({'payment_event': 'The capture must belong to the same order.'})
        if self.refund_id and self.order_id and self.refund.order_id != self.order_id:
            raise ValidationError({'refund': 'The refund must belong to the same order.'})

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Razorpay webhook deliveries are retained for audit and recovery.')


class PaymentProviderOperationQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Provider operation state must use the operation service.')

    def delete(self):
        raise ValidationError('Provider operations are retained for idempotency and recovery.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Provider operations must be created individually.')


class PaymentProviderOperation(models.Model):
    class Type(models.TextChoices):
        CREATE_ORDER = 'create_order', 'Create provider order'
        CREATE_REFUND = 'create_refund', 'Create provider refund'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        SUBMITTING = 'submitting', 'Submitting'
        SUCCEEDED = 'succeeded', 'Succeeded'
        UNKNOWN = 'unknown', 'Unknown outcome'
        FAILED = 'failed', 'Failed'
        RECONCILIATION_REQUIRED = 'reconciliation_required', 'Reconciliation required'

    operation_type = models.CharField(max_length=24, choices=Type.choices)
    payment_attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name='provider_operations', null=True, blank=True)
    refund = models.ForeignKey(Refund, on_delete=models.PROTECT, related_name='provider_operations', null=True, blank=True)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    request_fingerprint = models.CharField(max_length=64)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PENDING)
    provider_reference_id = models.CharField(max_length=128, blank=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    safe_error_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'catalog_paymentprovideroperation'
        ordering = ('created_at', 'id')
        indexes = [models.Index(fields=('status', 'updated_at'), name='cat_payop_status_time_idx')]
        constraints = [
            models.UniqueConstraint(fields=('payment_attempt',), condition=Q(operation_type='create_order'), name='cat_payop_attempt_order_uniq'),
            models.UniqueConstraint(fields=('refund',), condition=Q(operation_type='create_refund'), name='cat_payop_refund_uniq'),
            models.UniqueConstraint(fields=('operation_type', 'provider_reference_id'), condition=~Q(provider_reference_id=''), name='cat_payop_provider_ref_uniq'),
            models.CheckConstraint(
                condition=(Q(operation_type='create_order', payment_attempt__isnull=False, refund__isnull=True)
                           | Q(operation_type='create_refund', payment_attempt__isnull=True, refund__isnull=False)),
                name='cat_payop_link_shape_valid',
            ),
            models.CheckConstraint(condition=Q(operation_type__in=['create_order', 'create_refund']), name='cat_payop_type_valid'),
            models.CheckConstraint(condition=Q(status__in=['pending', 'submitting', 'succeeded', 'unknown', 'failed', 'reconciliation_required']), name='cat_payop_status_valid'),
            models.CheckConstraint(condition=Q(request_fingerprint__regex=r'^[0-9a-f]{64}$'), name='cat_payop_fingerprint_valid'),
            models.CheckConstraint(
                condition=(~Q(status='succeeded') | ~Q(provider_reference_id='')),
                name='cat_payop_success_ref_valid',
            ),
        ]

    objects = PaymentProviderOperationQuerySet.as_manager()

    def clean(self):
        super().clean()
        from apps.orders.models import Order

        if self.operation_type == self.Type.CREATE_ORDER:
            if self.payment_attempt_id is None or self.refund_id is not None:
                raise ValidationError('Create-order operations must reference only a PaymentAttempt.')
            if self.payment_attempt.order_id:
                if self.payment_attempt.order.payment_method != Order.PaymentMethod.RAZORPAY:
                    raise ValidationError({'payment_attempt': 'Provider order operations require online orders.'})
            elif self.payment_attempt.checkout_intent_id is None:
                raise ValidationError({'payment_attempt': 'Provider order operations require an Order or Checkout Intent.'})
        elif self.operation_type == self.Type.CREATE_REFUND:
            if self.refund_id is None or self.payment_attempt_id is not None:
                raise ValidationError('Create-refund operations must reference only a Refund.')
        else:
            raise ValidationError({'operation_type': 'Unsupported provider operation.'})

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self._state.adding:
            if (self.status != self.Status.PENDING or self.provider_reference_id
                    or self.attempt_count):
                raise ValidationError('Provider operations must begin in pending state.')
        else:
            stored = type(self)._base_manager.using(using).filter(pk=self.pk).first()
            if stored:
                immutable = (
                    'operation_type', 'payment_attempt_id', 'refund_id',
                    'idempotency_key', 'request_fingerprint', 'created_at',
                )
                if any(getattr(stored, field) != getattr(self, field) for field in immutable):
                    raise ValidationError('Provider operation identity is immutable.')
                lifecycle_changed = any(
                    getattr(stored, field) != getattr(self, field)
                    for field in ('status', 'provider_reference_id')
                )
                if lifecycle_changed and not getattr(self, '_provider_operation_authorized', False):
                    raise ValidationError('Provider operation state must use the operation service.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Provider operations are retained for idempotency and recovery.')

    def __str__(self):
        return f'{self.operation_type} operation {self.pk}'


