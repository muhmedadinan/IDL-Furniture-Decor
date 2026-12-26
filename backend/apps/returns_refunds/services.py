from decimal import Decimal
from uuid import uuid5

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.orders.models import Order
from apps.payments.models import PaymentEvent, Refund
from apps.returns_refunds.models import CustomerRefundRequest


def create_customer_refund_request_locked(*, order, actor, source, reason, idempotency_key, using):
    """Create one Admin-reviewed wallet request for safely refundable captures.

    Provider Refund rows are the authoritative existing allocations. Their
    requested, processing and succeeded amounts are counted once per capture,
    matching the payment service's refund allocation logic. Status markers and
    provider operations are not subtracted separately because they represent
    the same Refund allocation.
    """
    if (
        order.payment_method != Order.PaymentMethod.RAZORPAY
        or order.status != Order.Status.CANCELLED
    ):
        return None

    existing_request = CustomerRefundRequest.objects.using(using).select_for_update().filter(
        order_id=order.pk,
    ).first()
    request_key = uuid5(idempotency_key, 'customer-refund-request')
    if existing_request:
        if (
            existing_request.idempotency_key == request_key
            and existing_request.customer_id == order.customer_id
            and existing_request.reason == reason
        ):
            return existing_request
        raise ValidationError({'refund_request': 'A different refund request already exists for this order.'})

    capture_filter = Q(order=order)
    if order.checkout_intent_id:
        capture_filter |= Q(checkout_intent_id=order.checkout_intent_id)
    captures = list(
        PaymentEvent.objects.using(using).select_for_update()
        .filter(capture_filter, provider='razorpay')
        .order_by('pk')
    )
    remaining_captured = Decimal('0.00')
    for capture in captures:
        if capture.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED:
            continue
        if capture.processing_status == PaymentEvent.ProcessingStatus.REFUND_PENDING:
            actionable_refund_exists = Refund.objects.using(using).filter(
                payment_event=capture,
                status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING),
            ).exists()
            if not actionable_refund_exists:
                # This capture is marked for compensation but has no actionable
                # allocation; existing payment logic treats that as ambiguous.
                continue
        allocated = Refund.objects.using(using).filter(
            payment_event=capture,
            status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING, Refund.Status.SUCCEEDED),
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        if allocated > capture.amount:
            raise ValidationError({
                'refund_request': 'Existing provider refund allocations require manual reconciliation.'
            })
        remaining_captured += capture.amount - allocated

    amount = min(order.payable_total_inclusive, remaining_captured)
    if amount <= Decimal('0.00'):
        return None
    request = CustomerRefundRequest(
        order=order,
        customer_id=order.customer_id,
        amount=amount,
        currency=order.currency,
        source=source,
        reason=reason,
        idempotency_key=request_key,
    )
    request.save(using=using)
    return request


def decide_customer_refund_request(*, request_id, actor, decision, rejection_reason=''):
    """Record an idempotent Admin decision; this does not credit a wallet."""
    if decision not in {CustomerRefundRequest.Status.APPROVED, CustomerRefundRequest.Status.REJECTED}:
        raise ValidationError({'decision': 'Choose approve or reject.'})
    rejection_reason = (rejection_reason or '').strip()
    if decision == CustomerRefundRequest.Status.REJECTED and not rejection_reason:
        raise ValidationError({'rejection_reason': 'A rejection reason is required.'})
    if decision == CustomerRefundRequest.Status.APPROVED and rejection_reason:
        raise ValidationError({'rejection_reason': 'Approval cannot include a rejection reason.'})
    if actor is None:
        raise ValidationError({'actor': 'An authorized Admin is required.'})

    using = 'default'
    request_ref = CustomerRefundRequest.objects.using(using).filter(pk=request_id).values(
        'order_id',
    ).first()
    if request_ref is None:
        raise ValidationError({'refund_request': 'Refund request was not found.'})

    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().get(pk=request_ref['order_id'])
        request = CustomerRefundRequest.objects.using(using).select_for_update().get(
            pk=request_id,
            order_id=order.pk,
        )
        user_model = Order._meta.get_field('customer').remote_field.model
        locked_actor = user_model._base_manager.using(using).select_for_update().get(pk=actor.pk)
        if (
            locked_actor.role != 'admin'
            or not locked_actor.is_active
            or locked_actor.is_blocked
        ):
            raise ValidationError({'actor': 'Only an active, unblocked Admin may decide refund requests.'})
        if request.customer_id != order.customer_id or order.status != Order.Status.CANCELLED:
            raise ValidationError({'refund_request': 'This request requires manual reconciliation.'})

        if request.status == decision:
            if decision == CustomerRefundRequest.Status.REJECTED and request.rejection_reason != rejection_reason:
                raise ValidationError({'refund_request': 'The request already has a different Admin decision.'})
            return request
        if request.status != CustomerRefundRequest.Status.PENDING_REVIEW:
            raise ValidationError({'refund_request': 'This request already has a conflicting Admin decision.'})

        request.status = decision
        request.decided_at = timezone.now()
        request.decided_by = locked_actor
        request.rejection_reason = rejection_reason
        request._decision_authorized = True
        request.save(using=using, update_fields={
            'status', 'decided_at', 'decided_by', 'rejection_reason',
        })
        return request
