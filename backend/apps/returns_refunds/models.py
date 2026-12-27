from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q


RETURN_REASON_CHOICES = (
    ('Damaged or defective', 'Damaged or defective'),
    ('Wrong item received', 'Wrong item received'),
    ('Missing parts', 'Missing parts'),
    ('Item not as described', 'Item not as described'),
    ('No longer needed', 'No longer needed'),
    ('Other', 'Other'),
)

COMPANY_FAULT_RETURN_REASONS = frozenset({
    'Damaged or defective',
    'Wrong item received',
    'Missing parts',
    'Item not as described',
})


class CustomerRefundRequestQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Customer refund requests must use the controlled Admin decision service.')

    def delete(self):
        raise ValidationError('Customer refund requests are retained as financial records.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Customer refund requests must be created individually.')


class CustomerRefundRequest(models.Model):
    """Admin-reviewed wallet refund request for a cancelled online order.

    Approval records the decision only. Wallet credit is implemented separately.
    """

    class Status(models.TextChoices):
        PENDING_REVIEW = 'pending_review', 'Pending Admin review'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    class Source(models.TextChoices):
        CUSTOMER = 'customer', 'Customer cancellation'
        ADMIN = 'admin', 'Admin cancellation'

    order = models.OneToOneField(
        'orders.Order',
        on_delete=models.PROTECT,
        related_name='customer_refund_request',
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='customer_refund_requests',
    )
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING_REVIEW,
    )
    source = models.CharField(max_length=12, choices=Source.choices)
    reason = models.TextField()
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='decided_customer_refund_requests',
        null=True,
        blank=True,
    )
    rejection_reason = models.TextField(blank=True)

    objects = CustomerRefundRequestQuerySet.as_manager()

    class Meta:
        db_table = 'catalog_customerrefundrequest'
        ordering = ('-requested_at', '-id')
        indexes = [
            models.Index(fields=('status', 'requested_at'), name='cat_creq_status_time_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='cat_creq_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='cat_creq_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['pending_review', 'approved', 'rejected']),
                name='cat_creq_status_valid',
            ),
            models.CheckConstraint(
                condition=Q(source__in=['customer', 'admin']),
                name='cat_creq_source_valid',
            ),
            models.CheckConstraint(
                condition=Q(reason__regex=r'\S'),
                name='cat_creq_reason_required',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status='pending_review',
                        decided_at__isnull=True,
                        decided_by__isnull=True,
                        rejection_reason='',
                    )
                    | Q(
                        status='approved',
                        decided_at__isnull=False,
                        decided_by__isnull=False,
                        rejection_reason='',
                    )
                    | (
                        Q(
                            status='rejected',
                            decided_at__isnull=False,
                            decided_by__isnull=False,
                        ) & Q(rejection_reason__regex=r'\S')
                    )
                ),
                name='cat_creq_decision_valid',
            ),
        ]

    def clean(self):
        super().clean()
        from apps.orders.models import Order

        errors = {}
        if self.order_id:
            order = self.order
            if order.customer_id != self.customer_id:
                errors['customer'] = 'The request customer must own the order.'
            if order.payment_method != Order.PaymentMethod.RAZORPAY:
                errors['order'] = 'Only Razorpay orders are eligible for this refund workflow.'
            if order.status != Order.Status.CANCELLED:
                errors['order'] = 'Only cancelled orders are eligible for this refund workflow.'
            if self.amount is not None and self.amount > order.payable_total_inclusive:
                errors['amount'] = 'The request cannot exceed the original order payable amount.'
        if self.status == self.Status.PENDING_REVIEW:
            if self.decided_at is not None or self.decided_by_id is not None or self.rejection_reason:
                errors['status'] = 'A pending request cannot contain an Admin decision.'
        elif self.status in {self.Status.APPROVED, self.Status.REJECTED}:
            if self.decided_at is None or self.decided_by_id is None:
                errors['decided_at'] = 'An Admin decision requires its actor and timestamp.'
            if self.status == self.Status.APPROVED and self.rejection_reason:
                errors['rejection_reason'] = 'An approved request cannot have a rejection reason.'
            if self.status == self.Status.REJECTED and not self.rejection_reason.strip():
                errors['rejection_reason'] = 'A rejection reason is required.'
        if not self.reason or not self.reason.strip():
            errors['reason'] = 'The cancellation reason is required.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self.pk:
            stored = type(self)._base_manager.using(using).filter(pk=self.pk).first()
            if stored:
                if any(
                    getattr(stored, field) != getattr(self, field)
                    for field in (
                        'order_id', 'customer_id', 'amount', 'currency', 'source',
                        'reason', 'idempotency_key', 'requested_at',
                    )
                ):
                    raise ValidationError('Customer refund request details are immutable.')
                if (
                    any(
                        getattr(stored, field) != getattr(self, field)
                        for field in ('status', 'decided_at', 'decided_by_id', 'rejection_reason')
                    )
                    and not getattr(self, '_decision_authorized', False)
                ):
                    raise ValidationError('Customer refund decisions must use the controlled Admin service.')
        elif self._state.adding and self.status != self.Status.PENDING_REVIEW:
            raise ValidationError('New customer refund requests must await Admin review.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Customer refund requests are retained as financial records.')

    def __str__(self):
        return f'Customer refund request {self.pk} for order {self.order_id}'


class ReturnRequestQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Return requests must use the controlled return service.')

    def delete(self):
        raise ValidationError('Return requests are retained as audit records and cannot be deleted.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Return requests must be created individually through the return service.')


class ReturnRequestItemQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Return request items must use the controlled return service.')

    def delete(self):
        raise ValidationError('Return request items are retained as audit records and cannot be deleted.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Return request items must be created individually through the return service.')


class ReturnRequest(models.Model):
    """Customer post-delivery return request with mandatory Admin review."""

    class Status(models.TextChoices):
        PENDING_REVIEW = 'pending_review', 'Pending Admin review'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'

    order = models.OneToOneField(
        'orders.Order',
        on_delete=models.PROTECT,
        related_name='return_request',
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='return_requests',
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING_REVIEW,
    )
    currency = models.CharField(max_length=3, default='INR')
    product_refund_amount = models.DecimalField(
        max_digits=16, decimal_places=2, default=Decimal('0.00'),
    )
    shipping_refund_amount = models.DecimalField(
        max_digits=16, decimal_places=2, default=Decimal('0.00'),
    )
    refund_amount = models.DecimalField(
        max_digits=16, decimal_places=2, default=Decimal('0.00'),
    )
    wallet_credited = models.BooleanField(default=False)
    wallet_transaction_id = models.PositiveBigIntegerField(null=True, blank=True)
    inspection_notes = models.TextField(blank=True)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='decided_return_requests',
        null=True,
        blank=True,
    )
    rejection_reason = models.TextField(blank=True)

    objects = ReturnRequestQuerySet.as_manager()

    class Meta:
        db_table = 'returns_refunds_returnrequest'
        ordering = ('-requested_at', '-id')
        indexes = [
            models.Index(fields=('status', 'requested_at'), name='retreq_status_time_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    product_refund_amount__gte=Decimal('0.00'),
                    shipping_refund_amount__gte=Decimal('0.00'),
                    refund_amount__gte=Decimal('0.00'),
                ),
                name='retreq_amounts_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(
                    refund_amount=F('product_refund_amount') + F('shipping_refund_amount'),
                ),
                name='retreq_refund_matches_parts',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='retreq_currency_inr',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['pending_review', 'approved', 'rejected']),
                name='retreq_status_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status='pending_review',
                        decided_at__isnull=True,
                        decided_by__isnull=True,
                        rejection_reason='',
                        wallet_credited=False,
                    )
                    | Q(
                        status='approved',
                        decided_at__isnull=False,
                        decided_by__isnull=False,
                        rejection_reason='',
                    )
                    | (
                        Q(
                            status='rejected',
                            decided_at__isnull=False,
                            decided_by__isnull=False,
                            refund_amount=Decimal('0.00'),
                            wallet_credited=False,
                        ) & Q(rejection_reason__regex=r'\S')
                    )
                ),
                name='retreq_decision_valid',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        wallet_credited=True,
                        wallet_transaction_id__isnull=False,
                        refund_amount__gt=Decimal('0.00'),
                    )
                    | Q(
                        wallet_credited=False,
                        wallet_transaction_id__isnull=True,
                    )
                ),
                name='retreq_wallet_credit_consistent',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.order_id and self.customer_id and self.order.customer_id != self.customer_id:
            errors['customer'] = 'The return request customer must own the order.'
        if self.currency != 'INR':
            errors['currency'] = 'Return requests must use INR currency.'
        if (
            self.product_refund_amount is not None
            and self.shipping_refund_amount is not None
            and self.refund_amount is not None
            and self.refund_amount != self.product_refund_amount + self.shipping_refund_amount
        ):
            errors['refund_amount'] = 'Refund amount must equal product refund plus shipping refund.'
        if self.status == self.Status.PENDING_REVIEW:
            if (
                self.decided_at is not None
                or self.decided_by_id is not None
                or self.rejection_reason
                or self.wallet_credited
                or self.wallet_transaction_id is not None
            ):
                errors['status'] = 'A pending return request cannot contain an Admin decision or wallet credit.'
        elif self.status == self.Status.APPROVED:
            if self.decided_at is None or self.decided_by_id is None:
                errors['decided_at'] = 'An approved return requires its Admin actor and timestamp.'
            if self.rejection_reason:
                errors['rejection_reason'] = 'An approved return cannot have a rejection reason.'
            if self.wallet_credited and (self.wallet_transaction_id is None or self.refund_amount <= Decimal('0.00')):
                errors['wallet_credited'] = 'A credited return requires a positive refund and wallet transaction ID.'
            if not self.wallet_credited and self.wallet_transaction_id is not None:
                errors['wallet_transaction_id'] = 'Uncredited returns cannot record a wallet transaction ID.'
        elif self.status == self.Status.REJECTED:
            if self.decided_at is None or self.decided_by_id is None:
                errors['decided_at'] = 'A rejected return requires its Admin actor and timestamp.'
            if not (self.rejection_reason or '').strip():
                errors['rejection_reason'] = 'A rejection reason is required.'
            if self.refund_amount != Decimal('0.00') or self.wallet_credited or self.wallet_transaction_id is not None:
                errors['refund_amount'] = 'A rejected return cannot have a refund amount or wallet credit.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self._state.adding:
            if not getattr(self, '_return_service_authorized', False):
                raise ValidationError('Return requests must be created through the controlled return service.')
            if (
                self.status != self.Status.PENDING_REVIEW
                or self.product_refund_amount != Decimal('0.00')
                or self.shipping_refund_amount != Decimal('0.00')
                or self.refund_amount != Decimal('0.00')
                or self.wallet_credited
                or self.wallet_transaction_id is not None
                or self.decided_at is not None
                or self.decided_by_id is not None
                or self.rejection_reason
            ):
                raise ValidationError('New return requests must await Admin review without refund or decision fields.')
        elif self.pk:
            stored = type(self)._base_manager.using(using).filter(pk=self.pk).first()
            if stored is not None:
                if any(
                    getattr(stored, field) != getattr(self, field)
                    for field in ('order_id', 'customer_id', 'currency', 'idempotency_key', 'requested_at')
                ):
                    raise ValidationError('Return request identity and audit fields are immutable.')
                decision_fields = (
                    'status', 'product_refund_amount', 'shipping_refund_amount',
                    'refund_amount', 'wallet_credited', 'wallet_transaction_id',
                    'inspection_notes', 'decided_at', 'decided_by_id', 'rejection_reason',
                )
                if any(getattr(stored, field) != getattr(self, field) for field in decision_fields):
                    if not getattr(self, '_decision_authorized', False):
                        raise ValidationError('Return request decisions must use the controlled Admin return service.')
                    if stored.status != self.Status.PENDING_REVIEW:
                        raise ValidationError('Decided return requests are immutable.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Return requests are retained as audit records and cannot be deleted.')

    def __str__(self):
        return f'Return request {self.pk} for order {self.order_id}'


class ReturnRequestItem(models.Model):
    """Per-item return request details, inspection outcome, and restock tracking."""

    return_request = models.ForeignKey(
        ReturnRequest,
        on_delete=models.PROTECT,
        related_name='items',
    )
    order_item = models.ForeignKey(
        'orders.OrderItem',
        on_delete=models.PROTECT,
        related_name='return_request_items',
    )
    requested_quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    reason = models.CharField(max_length=64, choices=RETURN_REASON_CHOICES)
    explanation = models.TextField(blank=True)
    accepted_quantity = models.PositiveIntegerField(default=0)
    rejected_quantity = models.PositiveIntegerField(default=0)
    saleable_quantity = models.PositiveIntegerField(default=0)
    is_saleable = models.BooleanField(default=False)
    company_fault = models.BooleanField(default=False)
    inventory_restored = models.BooleanField(default=False)
    refund_amount = models.DecimalField(
        max_digits=16, decimal_places=2, default=Decimal('0.00'),
    )

    objects = ReturnRequestItemQuerySet.as_manager()

    class Meta:
        db_table = 'returns_refunds_returnrequestitem'
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(
                fields=('return_request', 'order_item'),
                name='retreqitem_request_orderitem_uniq',
            ),
            models.CheckConstraint(
                condition=Q(requested_quantity__gt=0),
                name='retreqitem_requested_qty_pos',
            ),
            models.CheckConstraint(
                condition=Q(
                    accepted_quantity__lte=F('requested_quantity'),
                    rejected_quantity__lte=F('requested_quantity'),
                ),
                name='retreqitem_outcome_qty_range',
            ),
            models.CheckConstraint(
                condition=Q(accepted_quantity=F('requested_quantity') - F('rejected_quantity'))
                | Q(accepted_quantity=0, rejected_quantity=0),
                name='retreqitem_qty_sum_valid',
            ),
            models.CheckConstraint(
                condition=Q(saleable_quantity__lte=F('accepted_quantity')),
                name='retreqitem_saleable_lte_accepted',
            ),
            models.CheckConstraint(
                condition=~Q(reason='Other') | Q(explanation__regex=r'\S'),
                name='retreqitem_other_expl_required',
            ),
            models.CheckConstraint(
                condition=Q(refund_amount__gte=Decimal('0.00')),
                name='retreqitem_refund_nonneg',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        valid_reasons = {value for value, _ in RETURN_REASON_CHOICES}
        if self.reason not in valid_reasons:
            errors['reason'] = 'Select a valid return reason.'
        if self.reason == 'Other' and not (self.explanation or '').strip():
            errors['explanation'] = 'Provide an explanation when selecting Other.'
        if self.order_item_id and self.return_request_id:
            if self.order_item.order_id != self.return_request.order_id:
                errors['order_item'] = 'Selected order item does not belong to this order.'
            if self.requested_quantity is not None and self.requested_quantity > self.order_item.quantity:
                errors['requested_quantity'] = 'Return quantity cannot exceed the purchased quantity.'
        if self.saleable_quantity > self.accepted_quantity:
            errors['saleable_quantity'] = 'Saleable quantity cannot exceed accepted quantity.'
        if self.is_saleable and self.saleable_quantity == 0:
            errors['is_saleable'] = 'Saleable flag requires a positive saleable quantity.'
        if not self.is_saleable and self.saleable_quantity > 0:
            errors['is_saleable'] = 'Positive saleable quantity requires is_saleable to be true.'
        if not (
            (self.accepted_quantity == 0 and self.rejected_quantity == 0)
            or (self.accepted_quantity + self.rejected_quantity == self.requested_quantity)
        ):
            errors['accepted_quantity'] = 'Accepted plus rejected quantity must equal requested quantity.'
        if self.company_fault and self.reason not in COMPANY_FAULT_RETURN_REASONS and self.reason != 'Other':
            errors['company_fault'] = 'Only company-fault or classified Other returns may set company_fault.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self._state.adding:
            if not getattr(self, '_return_service_authorized', False):
                raise ValidationError('Return request items must be created through the controlled return service.')
            if self.return_request_id and self.return_request.status != ReturnRequest.Status.PENDING_REVIEW:
                raise ValidationError('Items can only be added to a pending return request.')
            if (
                self.accepted_quantity != 0
                or self.rejected_quantity != 0
                or self.saleable_quantity != 0
                or self.is_saleable
                or self.company_fault
                or self.inventory_restored
                or self.refund_amount != Decimal('0.00')
            ):
                raise ValidationError('New return request items cannot contain decision or restock values.')
        elif self.pk:
            stored = type(self)._base_manager.using(using).select_related('return_request').filter(pk=self.pk).first()
            if stored is not None:
                if any(
                    getattr(stored, field) != getattr(self, field)
                    for field in ('return_request_id', 'order_item_id', 'requested_quantity', 'reason', 'explanation')
                ):
                    raise ValidationError('Return request item submission fields are immutable.')
                decision_fields = (
                    'accepted_quantity', 'rejected_quantity', 'saleable_quantity',
                    'is_saleable', 'company_fault', 'inventory_restored', 'refund_amount',
                )
                if any(getattr(stored, field) != getattr(self, field) for field in decision_fields):
                    if not getattr(self, '_decision_authorized', False):
                        raise ValidationError('Return request item decisions must use the controlled Admin return service.')
                    if stored.return_request.status != ReturnRequest.Status.PENDING_REVIEW:
                        raise ValidationError('Items belonging to a decided return request are immutable.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Return request items are retained as audit records and cannot be deleted.')

    def __str__(self):
        return f'Return item {self.pk} (OrderItem {self.order_item_id}, qty {self.requested_quantity})'
