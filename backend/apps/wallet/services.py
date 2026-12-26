from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from .models import Wallet, WalletHold, WalletTransaction


ZERO = Decimal('0.00')


class WalletOperationError(Exception):
    """Base exception for rejected wallet operations."""


class InsufficientWalletBalance(WalletOperationError):
    pass


class WalletIdempotencyConflict(WalletOperationError):
    pass


class WalletLedgerInconsistency(WalletOperationError):
    pass


def _validated_amount(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= ZERO or amount.as_tuple().exponent < -2:
            raise ValueError
        return amount.quantize(Decimal('0.01'))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError('Wallet amount must be positive and have at most two decimals.') from exc


def _validated_idempotency_key(value):
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValidationError('A valid idempotency key is required.') from exc


def _apply_wallet_entry(*, customer, amount, entry_type, reason, idempotency_key,
                        reference_type, reference_id, using, consuming_hold_id=None):
    if customer is None or getattr(customer, 'pk', None) is None:
        raise ValidationError('A saved customer is required for a wallet operation.')
    if not reference_type or not reference_type.strip() or not reference_id or not reference_id.strip():
        raise ValidationError('A transaction reference type and ID are required.')

    amount = _validated_amount(amount)
    idempotency_key = _validated_idempotency_key(idempotency_key)
    reference_type = reference_type.strip()
    reference_id = reference_id.strip()

    allowed_reasons = (
        {
            WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
            WalletTransaction.Reason.EXPIRED_INTENT_LATE_CAPTURE,
            WalletTransaction.Reason.ADDITIONAL_CAPTURE_AUTO_REFUND,
            WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
        }
        if entry_type == WalletTransaction.EntryType.CREDIT
        else {WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT}
    )
    if reason not in allowed_reasons:
        raise ValidationError('The transaction reason is not valid for this wallet operation.')

    with transaction.atomic(using=using):
        wallet, _ = Wallet.objects.using(using).get_or_create(customer_id=customer.pk)
        wallet = Wallet.objects.using(using).select_for_update().get(pk=wallet.pk)

        prior = WalletTransaction.objects.using(using).filter(
            idempotency_key=idempotency_key,
        ).first()
        if prior is not None:
            same_request = (
                prior.wallet_id == wallet.pk
                and prior.entry_type == entry_type
                and prior.reason == reason
                and prior.amount == amount
                and prior.reference_type == reference_type
                and prior.reference_id == reference_id
            )
            if not same_request:
                raise WalletIdempotencyConflict(
                    'The idempotency key was already used for a different wallet transaction.'
                )
            return prior

        latest = WalletTransaction.objects.using(using).filter(wallet=wallet).order_by('-id').first()
        if latest is None:
            if wallet.balance != ZERO:
                raise WalletLedgerInconsistency('Wallet balance has no matching transaction ledger.')
        elif latest.balance_after != wallet.balance:
            raise WalletLedgerInconsistency('Wallet balance does not match its latest ledger entry.')

        if entry_type == WalletTransaction.EntryType.DEBIT:
            active_holds = WalletHold.objects.using(using).filter(
                wallet=wallet, status=WalletHold.Status.ACTIVE,
            )
            if consuming_hold_id is not None:
                active_holds = active_holds.exclude(pk=consuming_hold_id)
            held_amount = active_holds.aggregate(total=Sum('amount'))['total'] or ZERO
            if wallet.balance - held_amount < amount:
                raise InsufficientWalletBalance('Available wallet balance is insufficient after active holds.')

        if entry_type == WalletTransaction.EntryType.CREDIT:
            new_balance = wallet.balance + amount
        else:
            if wallet.balance < amount:
                raise InsufficientWalletBalance('Wallet balance is insufficient for this debit.')
            new_balance = wallet.balance - amount

        wallet.balance = new_balance
        wallet._ledger_balance_update = True
        try:
            wallet.save(using=using, update_fields=['balance', 'updated_at'])
        finally:
            del wallet._ledger_balance_update
        try:
            return WalletTransaction.objects.using(using).create(
                wallet=wallet,
                entry_type=entry_type,
                reason=reason,
                amount=amount,
                balance_after=new_balance,
                currency='INR',
                idempotency_key=idempotency_key,
                reference_type=reference_type,
                reference_id=reference_id,
            )
        except IntegrityError as exc:
            # A global key collision from another wallet rolls this entire
            # atomic block back, including its balance update.
            raise WalletIdempotencyConflict(
                'The idempotency key was already used for another wallet transaction.'
            ) from exc


def credit_wallet(*, customer, amount, reason, idempotency_key, reference_type,
                  reference_id, using='default'):
    """Post a refund credit after the caller verifies its policy prerequisites.

    Orders/Payments callers must verify capture, cancellation/return eligibility,
    or Admin approval as required for ``reason`` before invoking this primitive.
    """
    return _apply_wallet_entry(
        customer=customer,
        amount=amount,
        entry_type=WalletTransaction.EntryType.CREDIT,
        reason=reason,
        idempotency_key=idempotency_key,
        reference_type=reference_type,
        reference_id=reference_id,
        using=using,
    )


def debit_wallet(*, customer, amount, idempotency_key, reference_type,
                 reference_id, using='default'):
    """Debit a wallet for a future checkout integration."""
    return _apply_wallet_entry(
        customer=customer,
        amount=amount,
        entry_type=WalletTransaction.EntryType.DEBIT,
        reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
        idempotency_key=idempotency_key,
        reference_type=reference_type,
        reference_id=reference_id,
        using=using,
    )


def hold_wallet_funds(*, customer, amount, checkout_intent, idempotency_key, using='default'):
    """Reserve wallet funds without debiting the auditable wallet ledger."""
    amount = _validated_amount(amount)
    idempotency_key = _validated_idempotency_key(idempotency_key)
    if not getattr(checkout_intent, 'pk', None) or checkout_intent.customer_id != customer.pk:
        raise ValidationError('A saved checkout intent owned by this customer is required.')
    with transaction.atomic(using=using):
        wallet, _ = Wallet.objects.using(using).get_or_create(customer_id=customer.pk)
        wallet = Wallet.objects.using(using).select_for_update().get(pk=wallet.pk)
        prior = WalletHold.objects.using(using).select_for_update().filter(
            checkout_intent=checkout_intent,
        ).first()
        if prior:
            if prior.wallet_id != wallet.pk or prior.amount != amount or prior.idempotency_key != idempotency_key:
                raise WalletIdempotencyConflict('This checkout intent already has a different wallet hold.')
            if prior.status != WalletHold.Status.ACTIVE:
                raise WalletIdempotencyConflict('This checkout intent wallet hold is already resolved.')
            return prior
        active_holds = WalletHold.objects.using(using).filter(
            wallet=wallet, status=WalletHold.Status.ACTIVE,
        ).aggregate(total=Sum('amount'))['total'] or ZERO
        if wallet.balance - active_holds < amount:
            raise InsufficientWalletBalance('Available wallet balance is insufficient for this checkout.')
        hold = WalletHold(
            wallet=wallet,
            checkout_intent=checkout_intent,
            amount=amount,
            idempotency_key=idempotency_key,
        )
        hold._wallet_service_authorized = True
        hold.save(using=using)
        return hold


def _resolve_wallet_hold(*, hold_id, status, customer=None, using='default'):
    with transaction.atomic(using=using):
        hold = WalletHold.objects.using(using).select_related('wallet').filter(pk=hold_id).first()
        if hold is None:
            raise ValidationError('Wallet hold was not found.')
        wallet = Wallet.objects.using(using).select_for_update().get(pk=hold.wallet_id)
        hold = WalletHold.objects.using(using).select_for_update().get(pk=hold.pk)
        if customer is not None and wallet.customer_id != customer.pk:
            raise ValidationError('Wallet hold does not belong to this customer.')
        if hold.status == status:
            return hold
        if hold.status != WalletHold.Status.ACTIVE:
            raise WalletIdempotencyConflict('Wallet hold has already been resolved differently.')
        if status == WalletHold.Status.CONSUMED:
            _apply_wallet_entry(
                customer=wallet.customer,
                amount=hold.amount,
                entry_type=WalletTransaction.EntryType.DEBIT,
                reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
                idempotency_key=hold.idempotency_key,
                reference_type='checkout_intent',
                reference_id=str(hold.checkout_intent_id),
                using=using,
                consuming_hold_id=hold.pk,
            )
        hold.status = status
        hold.resolved_at = timezone.now()
        WalletHold._base_manager.using(using).filter(
            pk=hold.pk, status=WalletHold.Status.ACTIVE,
        ).update(status=status, resolved_at=hold.resolved_at)
        hold.refresh_from_db(using=using)
        return hold


def release_wallet_hold(*, hold_id, customer=None, using='default'):
    return _resolve_wallet_hold(
        hold_id=hold_id, status=WalletHold.Status.RELEASED, customer=customer, using=using,
    )


def consume_wallet_hold(*, hold_id, customer=None, using='default'):
    return _resolve_wallet_hold(
        hold_id=hold_id, status=WalletHold.Status.CONSUMED, customer=customer, using=using,
    )
