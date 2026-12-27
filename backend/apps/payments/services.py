from dataclasses import dataclass
from decimal import Decimal
import re
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max, Sum
from django.utils import timezone

from common.money import _money
from apps.inventory.models import InventoryMovement
from apps.orders.models import Order, OrderItem, OrderStatusHistory
from apps.payments.models import PaymentAttempt, PaymentEvent, Refund

@dataclass(frozen=True)
class OnlinePaymentResult:
    order: Order
    disposition: str


def _existing_capture_disposition(capture, *, using):
    if capture.processing_status == PaymentEvent.ProcessingStatus.WALLET_CREDITED:
        return 'wallet_credited'
    if capture.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED:
        return 'reconciliation_required'
    if capture.processing_status == PaymentEvent.ProcessingStatus.REFUND_PENDING:
        actionable_refund_exists = Refund.objects.using(using).filter(
            payment_event=capture,
            status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING),
        ).exists()
        return 'refund_required' if actionable_refund_exists else 'reconciliation_required'
    return 'committed'

def _create_payment_attempt_transaction(*, order_id, idempotency_key):
    """Allocate a serialized retry attempt for a legacy pending Order."""
    if not isinstance(idempotency_key, UUID):
        try:
            idempotency_key = UUID(str(idempotency_key))
        except (TypeError, ValueError, AttributeError):
            raise ValidationError({'idempotency_key': 'A valid UUID idempotency key is required.'})
    using = 'default'
    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().get(pk=order_id)
        existing = PaymentAttempt.objects.using(using).filter(
            idempotency_key=idempotency_key,
        ).first()
        if existing:
            if existing.order_id != order.pk:
                raise ValidationError({'idempotency_key': 'This key is already used by another order.'})
            return existing
        if (
            order.payment_method != Order.PaymentMethod.RAZORPAY
            or order.status != Order.Status.PENDING_PAYMENT
            or order.payment_status not in {Order.PaymentStatus.PENDING, Order.PaymentStatus.FAILED}
        ):
            raise ValidationError({'order': 'A retry attempt is allowed only for a pending online order.'})
        order_items = list(order.items.order_by('product_id').values_list('id', flat=True))
        if not order_items:
            raise ValidationError({'order': 'The order has no item snapshots.'})
        next_number = (
            PaymentAttempt.objects.using(using)
            .filter(order=order)
            .aggregate(value=Max('attempt_number'))['value'] or 0
        ) + 1
        return PaymentAttempt.objects.using(using).create(
            order=order,
            attempt_number=next_number,
            amount=order.payable_total_inclusive,
            currency=order.currency,
            idempotency_key=idempotency_key,
        )


def create_payment_attempt(*, order_id, idempotency_key):
    try:
        return _create_payment_attempt_transaction(
            order_id=order_id,
            idempotency_key=idempotency_key,
        )
    except IntegrityError:
        existing = PaymentAttempt.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            if existing.order_id == order_id:
                return existing
            raise ValidationError({'idempotency_key': 'This key is already used by another order.'})
        raise
def _refund_for_capture_locked(*, capture, amount, reason_code, reason,
                               idempotency_key, requested_by, using):
    """Create only the still-unrefunded amount for a locked capture."""
    if capture.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED:
        raise ValidationError({
            'payment_event': 'This legacy capture requires manual refund reconciliation.'
        })
    existing = Refund.objects.using(using).filter(idempotency_key=idempotency_key).first()
    if existing:
        if (
            existing.payment_event_id != capture.pk
            or existing.reason_code != reason_code
        ):
            raise ValidationError({'idempotency_key': 'This refund key conflicts with its original request.'})
        return existing
    capture = PaymentEvent.objects.using(using).select_for_update().get(pk=capture.pk)
    allocated = Refund.objects.using(using).filter(
        payment_event=capture,
        status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING, Refund.Status.SUCCEEDED),
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    remaining = capture.amount - allocated
    refundable = min(amount, remaining)
    if refundable <= Decimal('0.00'):
        return None
    return Refund.objects.using(using).create(
        order_id=capture.order_id,
        payment_event=capture,
        provider=capture.provider,
        amount=refundable,
        currency=capture.currency,
        reason_code=reason_code,
        reason=reason,
        idempotency_key=idempotency_key,
        requested_by=requested_by,
    )


def _record_verified_online_payment_transaction(*, order_id, provider_reference, verified_at=None,
                                                 idempotency_key=None, provider_event_id=None,
                                                 captured_amount=None, payment_attempt_id=None):
    """Record a verified legacy capture, commit available stock, or credit Wallet."""
    from apps.inventory.services import _lock_order_products, _movement
    from apps.wallet.models import WalletTransaction
    from apps.wallet.services import credit_wallet

    if not provider_reference or len(provider_reference) > 128:
        raise ValidationError({'provider_reference': 'A valid verified provider reference is required.'})
    event_id = provider_event_id or provider_reference
    if not event_id or len(event_id) > 128:
        raise ValidationError({'provider_event_id': 'A valid provider event identifier is required.'})
    using = 'default'
    verified_at = verified_at or timezone.now()
    key = idempotency_key or uuid4()
    amount = _money(captured_amount, 'captured_amount') if captured_amount is not None else None
    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().get(pk=order_id)
        if order.payment_method != Order.PaymentMethod.RAZORPAY:
            raise ValidationError({'payment_method': 'Only online orders may receive online payment verification.'})
        amount = _money(order.payable_total_inclusive if amount is None else amount, 'captured_amount')
        if amount <= Decimal('0.00'):
            raise ValidationError({'captured_amount': 'A captured payment amount must be positive.'})
        existing = PaymentEvent.objects.using(using).select_for_update().filter(
            provider='razorpay', provider_capture_id=provider_reference,
        ).first()
        if existing:
            if (existing.order_id != order.pk or existing.provider_event_id != event_id
                    or existing.amount != amount
                    or (payment_attempt_id is not None and existing.attempt_id != payment_attempt_id)):
                raise ValidationError({'provider_reference': 'This provider capture conflicts with its original record.'})
            return OnlinePaymentResult(order, _existing_capture_disposition(existing, using=using))
        if PaymentEvent.objects.using(using).filter(provider='razorpay', provider_event_id=event_id).exists():
            raise ValidationError({'provider_event_id': 'This provider event is already attached to another capture.'})
        if payment_attempt_id is not None:
            attempt = PaymentAttempt.objects.using(using).select_for_update().filter(
                pk=payment_attempt_id, order=order,
            ).first()
            if attempt is None:
                raise ValidationError({'payment_attempt': 'The payment attempt does not belong to this order.'})
        else:
            attempt = PaymentAttempt.objects.using(using).select_for_update().filter(
                order=order,
            ).order_by('-attempt_number').first()
            if attempt is None:
                attempt = PaymentAttempt.objects.using(using).create(
                    order=order, attempt_number=1, amount=order.payable_total_inclusive,
                    currency=order.currency,
                )
        item_rows, products = _lock_order_products(order, using=using)
        amount_matches = amount == attempt.amount == order.payable_total_inclusive
        stock_available = bool(item_rows) and all(
            products[row['product_id']].available_stock >= row['quantity'] for row in item_rows
        )
        legacy_pending_order = (
            order.status == Order.Status.PENDING_PAYMENT
            and order.payment_status in {Order.PaymentStatus.PENDING, Order.PaymentStatus.FAILED}
            and not order.payment_verification_reference
        )
        if not amount_matches:
            PaymentEvent.objects.using(using).create(
                order=order, attempt=attempt, provider='razorpay',
                provider_event_id=event_id, provider_capture_id=provider_reference,
                amount=amount, currency=order.currency, captured_at=verified_at,
                processing_status=PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED,
                reconciliation_note='Verified legacy capture amount differs from the Order or attempt amount.',
            )
            PaymentAttempt.objects.using(using).filter(pk=attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
            return OnlinePaymentResult(order, 'reconciliation_required')

        if legacy_pending_order and stock_available:
            for row in item_rows:
                _movement(
                    product=products[row['product_id']],
                    movement_type=InventoryMovement.Type.SALE_COMMIT,
                    quantity=row['quantity'], physical_delta=-row['quantity'],
                    reason_code='legacy_verified_payment',
                    reason='Legacy pending Order stock checked and committed after verified payment.',
                    order_item=OrderItem.objects.using(using).get(pk=row['id']),
                    idempotency_key=uuid5(NAMESPACE_URL, f'legacy-capture:{provider_reference}:item:{row["id"]}'),
                    using=using,
                )
            capture = PaymentEvent.objects.using(using).create(
                order=order, attempt=attempt, provider='razorpay',
                provider_event_id=event_id, provider_capture_id=provider_reference,
                amount=amount, currency=order.currency, captured_at=verified_at,
                processing_status=PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
            )
            PaymentAttempt.objects.using(using).filter(pk=attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
            previous_status = order.status
            Order._base_manager.using(using).filter(pk=order.pk).update(
                status=Order.Status.CONFIRMED, payment_status=Order.PaymentStatus.PAID,
                payment_verification_reference=provider_reference, payment_verified_at=verified_at,
                confirmed_at=timezone.now(), updated_at=timezone.now(),
            )
            order.refresh_from_db(using=using)
            history = OrderStatusHistory(
                order=order, previous_status=previous_status, new_status=Order.Status.CONFIRMED,
                actor_type=OrderStatusHistory.ActorType.PROVIDER,
                reason_code='verified_online_payment',
                reason='Backend verified payment and atomically committed available stock.',
                requested_payment_status=Order.PaymentStatus.PAID, idempotency_key=key,
            )
            history._order_transition_authorized = True
            history.save(using=using)
            return OnlinePaymentResult(order, 'committed')

        if legacy_pending_order:
            capture = PaymentEvent.objects.using(using).create(
                order=order, attempt=attempt, provider='razorpay',
                provider_event_id=event_id, provider_capture_id=provider_reference,
                amount=amount, currency=order.currency, captured_at=verified_at,
                processing_status=PaymentEvent.ProcessingStatus.WALLET_CREDITED,
            )
            credit_wallet(
                customer=order.customer,
                amount=amount,
                reason=WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
                idempotency_key=uuid5(NAMESPACE_URL, f'idl-verified-capture-wallet:{provider_reference}'),
                reference_type='payment_capture',
                reference_id=provider_reference,
                using=using,
            )
            PaymentAttempt.objects.using(using).filter(pk=attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
            Order._base_manager.using(using).filter(pk=order.pk).update(
                payment_status=Order.PaymentStatus.REFUNDED,
                payment_verification_reference=provider_reference,
                payment_verified_at=verified_at,
                updated_at=timezone.now(),
            )
            order.refresh_from_db(using=using)
            return OnlinePaymentResult(order, 'wallet_credited')

        refund_reason = (
            Refund.ReasonCode.ADDITIONAL_CAPTURE
            if order.payment_verification_reference
            else Refund.ReasonCode.LATE_CAPTURE
        )
        capture = PaymentEvent.objects.using(using).create(
            order=order, attempt=attempt, provider='razorpay',
            provider_event_id=event_id, provider_capture_id=provider_reference,
            amount=amount, currency=order.currency, captured_at=verified_at,
            processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
        )
        _refund_for_capture_locked(
            capture=capture,
            amount=amount,
            reason_code=refund_reason,
            reason='Verified capture could not be allocated to this legacy Order.',
            idempotency_key=uuid5(NAMESPACE_URL, f'idl-legacy-capture-refund:{provider_reference}'),
            requested_by=None,
            using=using,
        )
        PaymentAttempt.objects.using(using).filter(pk=attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
        updates = {
            'payment_status': Order.PaymentStatus.REFUND_PENDING,
            'updated_at': timezone.now(),
        }
        if not order.payment_verification_reference:
            updates.update(payment_verification_reference=provider_reference, payment_verified_at=verified_at)
        Order._base_manager.using(using).filter(pk=order.pk).update(**updates)
        order.refresh_from_db(using=using)
        return OnlinePaymentResult(order, 'refund_required')

def record_verified_online_payment(*, order_id, provider_reference, verified_at=None,
                                    idempotency_key=None, provider_event_id=None,
                                    captured_amount=None, payment_attempt_id=None):
    """Record a provider-verified capture, mapping identifier races to conflicts."""
    try:
        return _record_verified_online_payment_transaction(
            order_id=order_id,
            provider_reference=provider_reference,
            verified_at=verified_at,
            idempotency_key=idempotency_key,
            provider_event_id=provider_event_id,
            captured_amount=captured_amount,
            payment_attempt_id=payment_attempt_id,
        )
    except IntegrityError:
        event_id = provider_event_id or provider_reference
        existing_capture = PaymentEvent.objects.filter(
            provider='razorpay', provider_capture_id=provider_reference,
        ).first()
        if existing_capture:
            expected_amount = (
                existing_capture.amount
                if captured_amount is None else _money(captured_amount, 'captured_amount')
            )
            if (
                existing_capture.order_id == order_id
                and existing_capture.provider_event_id == event_id
                and existing_capture.amount == expected_amount
            ):
                disposition = _existing_capture_disposition(existing_capture, using='default')
                return OnlinePaymentResult(existing_capture.order, disposition)
            raise ValidationError({'provider_reference': 'This provider capture is already associated with a different order or event.'})
        existing_event = PaymentEvent.objects.filter(
            provider='razorpay', provider_event_id=event_id,
        ).first()
        if existing_event:
            raise ValidationError({'provider_event_id': 'This provider event is already associated with another capture.'})
        raise


def record_verified_refund_completion(*, refund_id, order_id, payment_event_id,
                                      provider_refund_id, completed_at=None):
    """Record a completion asserted by a future trusted provider verifier.

    This operation does not contact or verify with Razorpay. The caller must
    supply provider-confirmed completion data after an integration is built.
    """
    if not provider_refund_id or len(provider_refund_id) > 128:
        raise ValidationError({'provider_refund_id': 'A valid provider refund reference is required.'})
    completed_at = completed_at or timezone.now()
    using = 'default'
    try:
        with transaction.atomic(using=using):
            refund_refs = Refund._base_manager.using(using).filter(pk=refund_id).values(
                'order_id', 'payment_event_id',
            ).first()
            if refund_refs is None:
                raise ValidationError({'refund': 'Refund request was not found.'})
            order = Order._base_manager.using(using).select_for_update().filter(
                pk=refund_refs['order_id'],
            ).first()
            if order is None or order.pk != order_id:
                raise ValidationError({'order': 'Refund does not belong to the expected order.'})
            capture = PaymentEvent._base_manager.using(using).select_for_update().filter(
                pk=refund_refs['payment_event_id'], order_id=order.pk,
            ).first()
            if capture is None or capture.pk != payment_event_id:
                raise ValidationError({'payment_event': 'Refund does not belong to the expected capture.'})
            refund = Refund._base_manager.using(using).select_for_update().get(pk=refund_id)
            if refund.order_id != order.pk or refund.payment_event_id != capture.pk:
                raise ValidationError({'refund': 'Refund ownership changed while processing completion.'})
            if refund.status == Refund.Status.SUCCEEDED:
                if refund.provider_refund_id == provider_refund_id:
                    return refund
                raise ValidationError({'provider_refund_id': 'A different refund completion is already recorded.'})
            if refund.status not in {Refund.Status.REQUESTED, Refund.Status.PROCESSING}:
                raise ValidationError({'status': 'This refund cannot transition to completed from its current state.'})
            collision = Refund._base_manager.using(using).filter(
                provider=refund.provider,
                provider_refund_id=provider_refund_id,
            ).exclude(pk=refund.pk).exists()
            if collision:
                raise ValidationError({'provider_refund_id': 'This provider refund reference is already in use.'})
            refund.status = Refund.Status.SUCCEEDED
            refund.provider_refund_id = provider_refund_id
            refund.completed_at = completed_at
            refund._verified_completion_authorized = True
            refund.save(using=using, update_fields={
                'status', 'provider_refund_id', 'completed_at', 'updated_at',
            })
            return refund
    except IntegrityError:
        collision = Refund.objects.filter(
            provider='razorpay', provider_refund_id=provider_refund_id,
        ).exclude(pk=refund_id).exists()
        if collision:
            raise ValidationError({'provider_refund_id': 'This provider refund reference is already in use.'})
        raise

def record_verified_checkout_intent_capture(*, intent_id, payment_attempt_id, provider_reference,
                                            provider_event_id, captured_amount, provider_order_id,
                                            captured_currency, verified_at=None,
                                            using='default'):
    """Persist provider-verified capture first, then retry-safe fulfil or compensate."""
    from apps.checkout.models import CheckoutIntent
    from apps.payments.models import PaymentAttempt, PaymentEvent
    from apps.checkout.services import fulfill_checkout_intent

    if not provider_reference or not provider_event_id:
        raise ValidationError({'payment': 'Verified provider identifiers are required.'})
    if (not isinstance(provider_order_id, str)
            or not re.fullmatch(r'[A-Za-z0-9_]{1,128}', provider_order_id)):
        raise ValidationError({'provider_order_id': 'A valid provider order ID is required.'})
    if (not isinstance(captured_currency, str)
            or not re.fullmatch(r'[A-Z]{3}', captured_currency)):
        raise ValidationError({'currency': 'A valid three-letter captured currency is required.'})
    amount = _money(captured_amount, 'captured_amount')
    if amount <= Decimal('0.00'):
        raise ValidationError({'captured_amount': 'A captured payment amount must be positive.'})
    verified_at = verified_at or timezone.now()
    needs_reconciliation = False
    with transaction.atomic(using=using):
        intent = CheckoutIntent.objects.using(using).select_for_update().get(pk=intent_id)
        attempt = PaymentAttempt.objects.using(using).select_for_update().filter(
            pk=payment_attempt_id, checkout_intent=intent,
        ).first()
        if attempt is None or attempt.amount != intent.razorpay_amount_inclusive:
            raise ValidationError({'payment_attempt': 'Payment attempt does not match this intent.'})
        if attempt.provider_order_id != provider_order_id:
            raise ValidationError({'provider_order_id': 'Provider order does not match this payment attempt.'})
        if captured_currency != attempt.currency:
            raise ValidationError({'currency': 'Captured payment currency does not match this payment attempt.'})
        existing = PaymentEvent.objects.using(using).select_for_update().filter(
            provider='razorpay', provider_capture_id=provider_reference,
        ).first()
        if existing:
            if (existing.checkout_intent_id != intent.pk or existing.attempt_id != attempt.pk
                    or existing.amount != amount or existing.currency != attempt.currency):
                raise ValidationError({'provider_reference': 'Capture conflicts with its existing record.'})
            event_collision = PaymentEvent.objects.using(using).filter(
                provider='razorpay', provider_event_id=provider_event_id,
            ).exclude(pk=existing.pk).exists()
            if event_collision:
                raise ValidationError({'provider_event_id': 'Provider event is already attached to another capture.'})
            capture_id = existing.pk
            needs_reconciliation = (
                existing.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED
                or amount != intent.razorpay_amount_inclusive
            )
        else:
            collision = PaymentEvent.objects.using(using).filter(
                provider='razorpay', provider_event_id=provider_event_id,
            ).exists()
            if collision:
                raise ValidationError({'provider_event_id': 'Provider event is already attached to another capture.'})
            capture = PaymentEvent.objects.using(using).create(
                order=None,
                checkout_intent=intent,
                attempt=attempt,
                provider='razorpay',
                provider_event_id=provider_event_id,
                provider_capture_id=provider_reference,
                amount=amount,
                currency=attempt.currency,
                captured_at=verified_at,
                processing_status=(
                    PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED
                    if amount != intent.razorpay_amount_inclusive
                    else PaymentEvent.ProcessingStatus.INTENT_CAPTURED
                ),
                reconciliation_note=(
                    'Verified capture amount differs from the immutable checkout intent amount.'
                    if amount != intent.razorpay_amount_inclusive else ''
                ),
            )
            PaymentAttempt.objects.using(using).filter(pk=attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
            capture_id = capture.pk
            needs_reconciliation = (
                amount != intent.razorpay_amount_inclusive
            )
    if needs_reconciliation:
        return None
    return fulfill_checkout_intent(intent_id=intent_id, payment_event_id=capture_id, using=using)


def update_checkout_capture_processing_status(*, capture, processing_status, using):
    """Persist the checkout outcome through the payment-event lifecycle guard."""
    capture.processing_status = processing_status
    capture._intent_resolution_authorized = True
    capture.save(using=using, update_fields={'processing_status'})
