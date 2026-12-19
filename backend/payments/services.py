from dataclasses import dataclass
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max, Sum
from django.utils import timezone

from common.money import _money
from inventory.models import InventoryMovement, InventoryReservation
from orders.models import Order, OrderItem, OrderStatusHistory
from payments.models import PaymentAttempt, PaymentEvent, Refund

@dataclass(frozen=True)
class OnlinePaymentResult:
    order: Order
    disposition: str


def _existing_capture_disposition(capture, *, using):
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
    """Allocate a serialized retry attempt while the online reservation is live."""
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
        reservations = list(
            InventoryReservation._base_manager.using(using).select_for_update()
            .filter(order_item_id__in=order_items)
            .order_by('order_item__product_id', 'pk')
        )
        now = timezone.now()
        if not order_items or len(reservations) != len(order_items) or any(
            row.status != InventoryReservation.Status.ACTIVE or row.expires_at <= now
            for row in reservations
        ):
            raise ValidationError({'order': 'The order no longer has a live inventory reservation.'})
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
    """Persist a trusted verifier's capture and either commit stock or queue refund.

    This service does not contact or authenticate a payment provider. Only a
    future backend verifier may call it with verified provider data.
    """
    from inventory.services import (
        _lock_order_products,
        _movement,
        _release_reservation_locked,
        _update_reservation_state,
    )

    if not provider_reference or len(provider_reference) > 128:
        raise ValidationError({'provider_reference': 'A valid verified provider reference is required.'})
    event_id = provider_event_id or provider_reference
    if not event_id or len(event_id) > 128:
        raise ValidationError({'provider_event_id': 'A valid provider event identifier is required.'})
    using = 'default'
    verified_at = verified_at or timezone.now()
    key = idempotency_key or uuid4()
    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().get(pk=order_id)
        if order.payment_method != Order.PaymentMethod.RAZORPAY:
            raise ValidationError({'payment_method': 'Only an online order can receive online payment verification.'})
        amount = _money(
            order.payable_total_inclusive if captured_amount is None else captured_amount,
            'captured_amount',
        )
        if amount <= Decimal('0.00'):
            raise ValidationError({'captured_amount': 'A captured payment amount must be positive.'})

        existing = PaymentEvent.objects.using(using).select_for_update().filter(
            provider='razorpay', provider_capture_id=provider_reference,
        ).first()
        if existing:
            expected_amount = (
                existing.amount
                if captured_amount is None
                else _money(captured_amount, 'captured_amount')
            )
            if (
                existing.order_id != order.pk
                or existing.provider_event_id != event_id
                or existing.amount != expected_amount
                or (payment_attempt_id is not None and existing.attempt_id != payment_attempt_id)
            ):
                raise ValidationError({'provider_reference': 'This provider capture conflicts with its original record.'})
            disposition = _existing_capture_disposition(existing, using=using)
            return OnlinePaymentResult(order, disposition)
        event_collision = PaymentEvent.objects.using(using).select_for_update().filter(
            provider='razorpay', provider_event_id=event_id,
        ).first()
        if event_collision:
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
                    order=order,
                    attempt_number=1,
                    amount=order.payable_total_inclusive,
                    currency=order.currency,
                )
        if attempt.amount != order.payable_total_inclusive:
            raise ValidationError({'payment_attempt': 'The payment attempt amount does not match the order total.'})

        item_rows, products = _lock_order_products(order, using=using)
        reservations = list(
            InventoryReservation._base_manager.using(using).select_for_update()
            .filter(order_item__order_id=order.pk).order_by('order_item__product_id', 'pk')
        )
        reservation_by_item = {row.order_item_id: row for row in reservations}
        now = timezone.now()
        live_reservation = bool(item_rows) and all(
            (reservation_by_item.get(row['id']) is not None
             and reservation_by_item[row['id']].status == InventoryReservation.Status.ACTIVE
             and reservation_by_item[row['id']].expires_at > now)
            for row in item_rows
        ) and order.status == Order.Status.PENDING_PAYMENT
        amount_matches = amount == order.payable_total_inclusive
        can_commit = live_reservation and amount_matches and not order.payment_verification_reference

        if can_commit:
            for item in item_rows:
                reservation = reservation_by_item[item['id']]
                product = products[item['product_id']]
                _movement(
                    product=product,
                    movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
                    quantity=item['quantity'],
                    physical_delta=-item['quantity'],
                    reserved_delta=-item['quantity'],
                    reason_code='online_payment_verified',
                    reason='Physical stock committed after verified payment.',
                    order_item=OrderItem.objects.using(using).get(pk=item['id']),
                    reservation=reservation,
                    idempotency_key=uuid5(reservation.idempotency_key, 'commit'),
                    using=using,
                )
                _update_reservation_state(reservation, InventoryReservation.Status.COMMITTED, using=using)

            capture = PaymentEvent.objects.using(using).create(
                order=order,
                attempt=attempt,
                provider='razorpay',
                provider_event_id=event_id,
                provider_capture_id=provider_reference,
                amount=amount,
                currency=order.currency,
                captured_at=verified_at,
                processing_status=PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
            )
            PaymentAttempt.objects.using(using).filter(pk=attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
            previous_status = order.status
            Order._base_manager.using(using).filter(pk=order.pk).update(
                status=Order.Status.CONFIRMED,
                payment_status=Order.PaymentStatus.PAID,
                payment_verification_reference=provider_reference,
                payment_verified_at=verified_at,
                confirmed_at=now,
                updated_at=now,
            )
            order.refresh_from_db(using=using)
            history = OrderStatusHistory(
                order=order,
                previous_status=previous_status,
                new_status=Order.Status.CONFIRMED,
                actor_type=OrderStatusHistory.ActorType.PROVIDER,
                reason_code='verified_online_payment',
                reason='Backend verified the payment and committed reserved inventory.',
                requested_payment_status=Order.PaymentStatus.PAID,
                idempotency_key=key,
            )
            history._order_transition_authorized = True
            history.save(using=using)
            return OnlinePaymentResult(order, 'committed')

        # An expired/cancelled order, a second distinct capture, or an amount
        # mismatch is recorded and compensated without allocating inventory.
        for item in item_rows:
            reservation = reservation_by_item.get(item['id'])
            if reservation and reservation.status == InventoryReservation.Status.ACTIVE:
                _release_reservation_locked(
                    reservation,
                    product=products[item['product_id']],
                    actor=None,
                    reason='Verified capture cannot use an expired, cancelled, or mismatched order reservation.',
                    movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
                    status=InventoryReservation.Status.EXPIRED,
                    using=using,
                )
        if order.status == Order.Status.PENDING_PAYMENT:
            order.transition_to(
                Order.Status.EXPIRED,
                source=OrderStatusHistory.ActorType.SYSTEM,
                reason='Payment capture could not be matched to a live reservation and payable amount.',
                idempotency_key=uuid5(key, 'non-committable-order-expiry'),
            )
            order.refresh_from_db(using=using)

        capture = PaymentEvent.objects.using(using).create(
            order=order,
            attempt=attempt,
            provider='razorpay',
            provider_event_id=event_id,
            provider_capture_id=provider_reference,
            amount=amount,
            currency=order.currency,
            captured_at=verified_at,
            processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
        )
        PaymentAttempt.objects.using(using).filter(pk=attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
        reason_code = (
            Refund.ReasonCode.LATE_CAPTURE
            if order.status in {Order.Status.EXPIRED, Order.Status.CANCELLED}
            else Refund.ReasonCode.ADDITIONAL_CAPTURE
        )
        refund_key = uuid5(NAMESPACE_URL, f'idl-refund:{capture.provider}:{provider_reference}')
        _refund_for_capture_locked(
            capture=capture,
            amount=capture.amount,
            reason_code=reason_code,
            reason=(
                'Captured payment cannot be fulfilled because inventory was no longer reserved '
                'or the capture amount does not match the order.'
            ),
            idempotency_key=refund_key,
            requested_by=None,
            using=using,
        )
        payment_updates = {
            'payment_status': Order.PaymentStatus.REFUND_PENDING,
            'payment_verified_at': order.payment_verified_at or verified_at,
            'updated_at': now,
        }
        if not order.payment_verification_reference:
            payment_updates['payment_verification_reference'] = provider_reference
        Order._base_manager.using(using).filter(pk=order.pk).update(**payment_updates)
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
