"""Order creation and customer refund-request services."""

from decimal import Decimal
from uuid import uuid5

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import Address
from cart.models import Cart, CartItem
from payments.models import PaymentEvent, Refund
from orders.models import CustomerRefundRequest, Order


def create_order_from_cart(*, customer, delivery_address, payment_method,
                           shipping_amount_inclusive=None):
    """Create a COD order or an online order with its inventory reservation."""
    from catalog.services import _create_order, get_order_shipping_amount_inclusive

    using = customer._state.db or 'default'
    with transaction.atomic(using=using):
        if shipping_amount_inclusive is None:
            shipping_amount_inclusive = get_order_shipping_amount_inclusive(
                using=using,
                lock=True,
            )
        user_model = Order._meta.get_field('customer').remote_field.model
        locked_customer = user_model._base_manager.using(using).select_for_update().get(pk=customer.pk)
        if (
            locked_customer.role != 'customer'
            or not locked_customer.is_active
            or locked_customer.is_blocked
        ):
            raise ValidationError({'customer': 'Only an active customer may create an order.'})
        address = Address._base_manager.using(using).select_for_update().filter(
            pk=getattr(delivery_address, 'pk', delivery_address),
            user=locked_customer,
        ).first()
        if address is None:
            raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
        cart, _ = Cart.objects.using(using).get_or_create(customer=locked_customer)
        cart = Cart.objects.using(using).select_for_update().get(pk=cart.pk)
        requested_items = list(
            CartItem.objects.using(using).filter(cart=cart)
            .order_by('product_id').values('product_id', 'quantity')
        )
        return _create_order(
            customer=locked_customer,
            address=address,
            payment_method=payment_method,
            shipping_amount_inclusive=shipping_amount_inclusive,
            requested_items=requested_items,
            cart=cart,
            using=using,
        )


def create_cod_order_with_items(*, items, **order_fields):
    """Compatibility service for existing internal callers; prices are re-read."""
    from catalog.services import _create_order

    customer = order_fields.get('customer')
    address = order_fields.get('delivery_address')
    if customer is None or address is None:
        raise ValidationError({'order': 'Customer and saved delivery address are required.'})
    using = customer._state.db or 'default'
    requested_items = []
    for item in items:
        product = item.get('product')
        requested_items.append({
            'product_id': getattr(product, 'pk', item.get('product_id')),
            'quantity': item.get('quantity'),
        })
    with transaction.atomic(using=using):
        locked_customer = type(customer)._base_manager.using(using).select_for_update().get(pk=customer.pk)
        locked_address = Address._base_manager.using(using).select_for_update().filter(
            pk=address.pk,
            user=locked_customer,
        ).first()
        if locked_address is None:
            raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
        return _create_order(
            customer=locked_customer,
            address=locked_address,
            payment_method=Order.PaymentMethod.COD,
            shipping_amount_inclusive=order_fields.get('shipping_amount_inclusive', Decimal('0.00')),
            requested_items=requested_items,
            using=using,
        )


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

    captures = list(
        PaymentEvent.objects.using(using).select_for_update()
        .filter(order=order, provider='razorpay')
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
