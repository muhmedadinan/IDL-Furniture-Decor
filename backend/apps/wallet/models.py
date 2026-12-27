from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class WalletQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if 'balance' in kwargs:
            raise ValidationError('Wallet balance can only change with a ledger transaction.')
        return super().update(**kwargs)


class Wallet(models.Model):
    customer = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='wallet',
    )
    balance = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal('0.00'),
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = WalletQuerySet.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(balance__gte=Decimal('0.00')),
                name='wallet_balance_nonnegative',
            ),
        ]

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or self._state.db or 'default'
        if self._state.adding:
            if self.balance != Decimal('0.00'):
                raise ValidationError('A wallet must start with a zero balance.')
        else:
            original_balance = type(self).objects.using(using).filter(pk=self.pk).values_list(
                'balance', flat=True,
            ).first()
            if (
                original_balance is not None
                and original_balance != self.balance
                and not getattr(self, '_ledger_balance_update', False)
            ):
                raise ValidationError('Wallet balance can only change with a ledger transaction.')
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'Wallet {self.pk}'


class WalletTransactionQuerySet(models.QuerySet):
    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Wallet transactions must be recorded by the wallet service.')

    def update(self, **kwargs):
        raise ValidationError('Wallet transactions are append-only.')

    def delete(self):
        raise ValidationError('Wallet transactions are append-only.')


class WalletTransaction(models.Model):
    class EntryType(models.TextChoices):
        CREDIT = 'credit', 'Credit'
        DEBIT = 'debit', 'Debit'

    class Reason(models.TextChoices):
        STOCK_SHORTAGE_AUTO_REFUND = (
            'stock_shortage_auto_refund',
            'Automatic refund because stock became unavailable',
        )
        EXPIRED_INTENT_LATE_CAPTURE = (
            'expired_intent_late_capture',
            'Automatic Wallet credit for a capture against an explicitly expired checkout intent',
        )
        ADDITIONAL_CAPTURE_AUTO_REFUND = (
            'additional_capture_auto_refund',
            'Automatic Wallet credit for an additional verified capture',
        )
        PRE_SHIPMENT_CANCELLATION_AUTO_REFUND = (
            'pre_shipment_cancellation_auto_refund',
            'Automatic eligible pre-shipment cancellation refund',
        )
        ADMIN_APPROVED_REFUND = (
            'admin_approved_refund',
            'Admin-approved cancellation or return refund',
        )
        CHECKOUT_WALLET_DEBIT = 'checkout_wallet_debit', 'Checkout wallet debit'

    wallet = models.ForeignKey(
        Wallet,
        on_delete=models.PROTECT,
        related_name='transactions',
    )
    entry_type = models.CharField(max_length=8, choices=EntryType.choices)
    reason = models.CharField(max_length=48, choices=Reason.choices)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    balance_after = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    idempotency_key = models.UUIDField(unique=True)
    reference_type = models.CharField(max_length=64)
    reference_id = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = WalletTransactionQuerySet.as_manager()

    class Meta:
        ordering = ('created_at', 'id')
        indexes = [
            models.Index(fields=['wallet', 'created_at'], name='wallet_txn_wallet_time_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal('0.00')),
                name='wallet_txn_amount_positive',
            ),
            models.CheckConstraint(
                condition=Q(balance_after__gte=Decimal('0.00')),
                name='wallet_txn_balance_nonnegative',
            ),
            models.CheckConstraint(
                condition=Q(currency='INR'),
                name='wallet_txn_currency_inr',
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        entry_type='credit',
                        reason__in=[
                            'stock_shortage_auto_refund',
                            'expired_intent_late_capture',
                            'additional_capture_auto_refund',
                            'pre_shipment_cancellation_auto_refund',
                            'admin_approved_refund',
                        ],
                    )
                    | Q(entry_type='debit', reason='checkout_wallet_debit')
                ),
                name='wallet_txn_type_reason_valid',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Wallet transactions are append-only.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Wallet transactions are append-only.')

    def __str__(self):
        return f'{self.entry_type} {self.amount} {self.currency}'


class WalletHoldQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Wallet holds must transition through wallet services.')

    def delete(self):
        raise ValidationError('Wallet holds are retained for checkout audit.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Wallet holds must be created individually through wallet services.')


class WalletHold(models.Model):
    """Funds reserved for a customer-controlled checkout intent."""

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        CONSUMED = 'consumed', 'Consumed'
        RELEASED = 'released', 'Released'

    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, related_name='holds')
    checkout_intent = models.OneToOneField(
        'checkout.CheckoutIntent', on_delete=models.PROTECT, related_name='wallet_hold',
    )
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    idempotency_key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='wallet_hold_amount_positive'),
            models.CheckConstraint(
                condition=(Q(status='active', resolved_at__isnull=True)
                           | Q(status__in=['consumed', 'released'], resolved_at__isnull=False)),
                name='wallet_hold_status_resolution_valid',
            ),
        ]
        indexes = [models.Index(fields=('wallet', 'status'), name='wallet_hold_wallet_state_idx')]

    objects = WalletHoldQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if not self._state.adding or not getattr(self, '_wallet_service_authorized', False):
            raise ValidationError('Wallet holds must be created or transitioned through wallet services.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Wallet holds are retained for checkout audit.')
