"""Transactional order and inventory operations.

Payment-provider communication is deliberately outside this module. The online
payment entry point accepts only a provider reference supplied by a future
backend verifier; it must never be called with unverified client data.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Max, Sum
from django.utils import timezone

from accounts.models import Address

from .constants import MAX_CART_ITEM_QUANTITY, MAX_COD_ORDER_TOTAL, ONLINE_STOCK_RESERVATION_MINUTES
from .models import (
    Cart,
    CartItem,
    Category,
    CommerceConfiguration,
    InventoryMovement,
    InventoryReservation,
    Order,
    OrderItem,
    OrderStatusHistory,
    PaymentAttempt,
    PaymentEvent,
    Refund,
    Product,
)


CENT = Decimal('0.01')


class CommerceConfigurationUnavailable(Exception):
    """Raised when the required singleton shipping configuration is missing."""


def get_order_shipping_amount_inclusive(*, using='default', lock=False):
    """Read the persisted GST-inclusive shipping amount, optionally with a row lock."""
    configuration = CommerceConfiguration.objects.using(using)
    if lock:
        configuration = configuration.select_for_update()
    try:
        return configuration.get(
            pk=CommerceConfiguration.SINGLETON_PK,
        ).shipping_amount_inclusive
    except CommerceConfiguration.DoesNotExist as exc:
        raise CommerceConfigurationUnavailable from exc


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


def _money(value, field):
    try:
        amount = Decimal(str(value)).quantize(CENT)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field: 'Provide a valid INR amount with at most two decimal places.'})
    if not amount.is_finite() or amount < 0 or Decimal(str(value)) != amount:
        raise ValidationError({field: 'Amount must be nonnegative and use at most two decimal places.'})
    return amount


def _lock_products(product_ids, *, using):
    ids = sorted(set(product_ids))
    products = list(
        Product._base_manager.using(using)
        .select_for_update()
        .filter(pk__in=ids)
        .order_by('pk')
    )
    if len(products) != len(ids):
        raise ValidationError({'items': 'One or more selected products are unavailable.'})
    category_ids = sorted({product.category_id for product in products})
    categories = {
        category.pk: category
        for category in Category._base_manager.using(using)
        .select_for_update()
        .filter(pk__in=category_ids)
        .order_by('pk')
    }
    for product in products:
        category = categories.get(product.category_id)
        if product.is_deleted or not product.is_published:
            raise ValidationError({'items': f'{product.name} is not available for purchase.'})
        if category is None or category.is_deleted or not category.is_active:
            raise ValidationError({'items': f'{product.name} is not available for purchase.'})
    return {product.pk: product for product in products}


def _locked_actor(actor, *, using):
    if actor is None:
        return None
    user_model = Order._meta.get_field('customer').remote_field.model
    return user_model._base_manager.using(using).select_for_update().get(pk=actor.pk)


def _movement(*, product, movement_type, quantity, physical_delta=0,
              reserved_delta=0, quarantined_delta=0, non_saleable_delta=0,
              reason_code, reason='', actor=None, order_item=None,
              reservation=None, idempotency_key=None, using):
    key = idempotency_key or uuid4()
    existing = InventoryMovement.objects.using(using).filter(idempotency_key=key).first()
    expected = (
        product.pk, movement_type, quantity, physical_delta, reserved_delta,
        quarantined_delta, non_saleable_delta, getattr(order_item, 'pk', None),
        getattr(reservation, 'pk', None), getattr(actor, 'pk', None),
    )
    if existing:
        actual = (
            existing.product_id, existing.movement_type, existing.quantity,
            existing.physical_delta, existing.reserved_delta,
            existing.quarantined_delta, existing.non_saleable_delta,
            existing.order_item_id, existing.reservation_id, existing.actor_id,
        )
        if actual != expected:
            raise ValidationError({'idempotency_key': 'This inventory key conflicts with an earlier movement.'})
        return existing

    updated = Product._base_manager.using(using).filter(pk=product.pk).update(
        stock_quantity=F('stock_quantity') + physical_delta,
        reserved_quantity=F('reserved_quantity') + reserved_delta,
        quarantined_quantity=F('quarantined_quantity') + quarantined_delta,
        non_saleable_quantity=F('non_saleable_quantity') + non_saleable_delta,
    )
    if not updated:
        raise ValidationError({'product': 'The inventory product no longer exists.'})
    product.refresh_from_db(using=using)
    movement = InventoryMovement(
        product=product,
        order_item=order_item,
        reservation=reservation,
        movement_type=movement_type,
        quantity=quantity,
        physical_delta=physical_delta,
        reserved_delta=reserved_delta,
        quarantined_delta=quarantined_delta,
        non_saleable_delta=non_saleable_delta,
        reason_code=reason_code,
        reason=reason,
        actor=actor,
        idempotency_key=key,
    )
    movement._inventory_service_authorized = True
    movement.save(using=using)
    return movement


def record_product_stock_adjustment(*, product, quantity, delta, actor=None,
                                    reason_code='stock_adjustment', reason=''):
    """Append the ledger event for a Product.save stock change.

    Product.save has already written the new physical count inside the same
    transaction. This helper records that exact change without applying it a
    second time.
    """
    using = product._state.db or 'default'
    if quantity <= 0 or abs(delta) != quantity:
        raise ValidationError({'quantity': 'Stock adjustment quantity must match its delta.'})
    movement = InventoryMovement(
        product=product,
        movement_type=InventoryMovement.Type.STOCK_RECEIPT if delta > 0 else InventoryMovement.Type.STOCK_ADJUSTMENT,
        quantity=quantity,
        physical_delta=delta,
        reason_code=reason_code,
        reason=reason or (
            'Opening physical stock recorded from the existing Product balance.'
            if reason_code == 'initial_stock'
            else 'Physical stock adjusted through Admin product management.'
        ),
        actor=actor,
    )
    movement._inventory_service_authorized = True
    movement.save(using=using)
    return movement


def _validate_quantity(product, quantity):
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        raise ValidationError({'quantity': 'Quantity must be a positive integer.'})
    if quantity > min(MAX_CART_ITEM_QUANTITY, product.maximum_quantity_per_customer):
        raise ValidationError({
            'quantity': f'Quantity cannot exceed this product limit of {min(MAX_CART_ITEM_QUANTITY, product.maximum_quantity_per_customer)} per order.'
        })
    if quantity > product.available_stock:
        raise ValidationError({'quantity': f'Only {product.available_stock} unit(s) are currently available.'})


def _snapshots(customer, address):
    if address.user_id != customer.pk:
        raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
    return {
        'customer_name_snapshot': address.full_name,
        'customer_mobile_snapshot': address.phone_number,
        'delivery_address_line_1_snapshot': address.address_line_1,
        'delivery_address_line_2_snapshot': address.address_line_2,
        'delivery_city_snapshot': address.city,
        'delivery_state_snapshot': address.state,
        'delivery_postal_code_snapshot': address.postal_code,
        'delivery_country_snapshot': address.country,
    }


def _create_order(*, customer, address, payment_method, shipping_amount_inclusive,
                  requested_items, cart=None, using):
    shipping = _money(shipping_amount_inclusive, 'shipping_amount_inclusive')
    if payment_method not in {Order.PaymentMethod.COD, Order.PaymentMethod.RAZORPAY}:
        raise ValidationError({'payment_method': 'Select a supported payment method.'})
    if not requested_items:
        raise ValidationError({'items': 'An order cannot be created without cart items.'})

    product_by_id = _lock_products(
        [row['product_id'] for row in requested_items], using=using,
    )
    quantities = {}
    for row in requested_items:
        product_id = row['product_id']
        if product_id in quantities:
            raise ValidationError({'items': 'A product may appear only once in an order.'})
        quantity = row['quantity']
        product = product_by_id[product_id]
        _validate_quantity(product, quantity)
        quantities[product_id] = quantity

    subtotal = sum(
        (product_by_id[product_id].price * quantity
         for product_id, quantity in quantities.items()),
        Decimal('0.00'),
    ).quantize(CENT)
    payable = subtotal + shipping
    if payment_method == Order.PaymentMethod.COD and payable > MAX_COD_ORDER_TOTAL:
        raise ValidationError({
            'payment_method': 'COD is available only when the final amount is ₹10,000 or less.'
        })

    now = timezone.now()
    is_cod = payment_method == Order.PaymentMethod.COD
    order = Order(
        customer=customer,
        delivery_address=address,
        **_snapshots(customer, address),
        status=Order.Status.CONFIRMED if is_cod else Order.Status.PENDING_PAYMENT,
        payment_method=payment_method,
        payment_status=Order.PaymentStatus.PENDING,
        items_subtotal_inclusive=subtotal,
        shipping_amount_inclusive=shipping,
        payable_total_inclusive=payable,
        confirmed_at=now if is_cod else None,
    )
    if is_cod:
        order._cod_snapshot_creation_authorized = True
    # Both methods write their first status event after item snapshots exist.
    order._defer_creation_history = True
    order.save(using=using)

    if not is_cod:
        PaymentAttempt.objects.using(using).create(
            order=order,
            attempt_number=1,
            amount=payable,
            currency=order.currency,
        )

    reservations = []
    created_items = []
    for product_id in sorted(quantities):
        product = product_by_id[product_id]
        quantity = quantities[product_id]
        item = OrderItem(
            order=order,
            product=product,
            product_name_snapshot=product.name,
            unit_price_inclusive=product.price,
            quantity=quantity,
            line_total_inclusive=(product.price * quantity).quantize(CENT),
        )
        item.save(using=using)
        created_items.append(item)

        if is_cod:
            _movement(
                product=product,
                movement_type=InventoryMovement.Type.SALE_COMMIT,
                quantity=quantity,
                physical_delta=-quantity,
                reason_code='cod_order_confirmed',
                reason='Physical inventory committed when the COD order was confirmed.',
                order_item=item,
                using=using,
            )
        else:
            reservation = InventoryReservation(
                order_item=item,
                quantity=quantity,
                status=InventoryReservation.Status.ACTIVE,
                expires_at=now + timedelta(minutes=ONLINE_STOCK_RESERVATION_MINUTES),
            )
            reservation._inventory_service_authorized = True
            reservation.save(using=using)
            _movement(
                product=product,
                movement_type=InventoryMovement.Type.RESERVATION_HOLD,
                quantity=quantity,
                reserved_delta=quantity,
                reason_code='online_order_reservation',
                reason='Inventory reserved pending verified online payment.',
                order_item=item,
                reservation=reservation,
                using=using,
            )
            reservations.append(reservation)

    order._validate_item_snapshot_total()
    history = OrderStatusHistory(
        order=order,
        previous_status=None,
        new_status=order.status,
        actor=customer,
        actor_type=OrderStatusHistory.ActorType.CUSTOMER,
        reason_code='order_created',
        reason='COD order automatically confirmed.' if is_cod else 'Online order awaiting payment.',
    )
    history._order_transition_authorized = True
    history.save(using=using)
    if cart is not None:
        cart.items.all().delete()
    return order


def create_order_from_cart(*, customer, delivery_address, payment_method,
                           shipping_amount_inclusive=None):
    """Create a COD order or 15-minute online inventory reservation from Cart."""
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
def create_cod_order_with_items(*, items, **order_fields):
    """Compatibility service for existing internal callers; prices are re-read."""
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


def _update_reservation_state(reservation, status, *, using):
    return InventoryReservation._base_manager.using(using).filter(
        pk=reservation.pk,
        status=InventoryReservation.Status.ACTIVE,
    ).update(status=status, resolved_at=timezone.now(), updated_at=timezone.now())


def _lock_order_products(order, *, using):
    item_rows = list(order.items.order_by('product_id').values('id', 'product_id', 'quantity'))
    ids = sorted({row['product_id'] for row in item_rows})
    products = list(
        Product._base_manager.using(using).select_for_update()
        .filter(pk__in=ids).order_by('pk')
    )
    if len(products) != len(ids):
        raise ValidationError({'items': 'A historical order product is missing.'})
    return item_rows, {product.pk: product for product in products}


def _release_reservation_locked(reservation, *, product, actor, reason,
                                movement_type, status, using):
    if reservation.status != InventoryReservation.Status.ACTIVE:
        return False
    movement = InventoryMovement.objects.using(using).filter(
        reservation=reservation,
        movement_type=movement_type,
    ).first()
    if movement is None:
        _movement(
            product=product,
            movement_type=movement_type,
            quantity=reservation.quantity,
            reserved_delta=-reservation.quantity,
            reason_code='reservation_expired' if status == InventoryReservation.Status.EXPIRED else 'reservation_released',
            reason=reason,
            actor=actor,
            order_item=reservation.order_item,
            reservation=reservation,
            idempotency_key=uuid5(reservation.idempotency_key, movement_type),
            using=using,
        )
    _update_reservation_state(reservation, status, using=using)
    return True


def expire_online_reservations(*, now=None, batch_size=100, order_ids=None):
    """Release due reservations and expire their pending orders idempotently."""
    now = now or timezone.now()
    due_reservations = InventoryReservation.objects.filter(
        status=InventoryReservation.Status.ACTIVE,
        expires_at__lte=now,
        order_item__order__payment_method=Order.PaymentMethod.RAZORPAY,
    )
    if order_ids is not None:
        due_reservations = due_reservations.filter(order_item__order_id__in=order_ids)
    due_ids = list(
        due_reservations.order_by('expires_at', 'id').values_list('id', flat=True)[:batch_size]
    )
    expired = 0
    processed_orders = set()
    for reservation_id in due_ids:
        # Lock order before product in every reservation lifecycle operation.
        order_id = InventoryReservation.objects.filter(pk=reservation_id).values_list(
            'order_item__order_id', flat=True,
        ).first()
        if order_id is None:
            continue
        if order_id in processed_orders:
            continue
        processed_orders.add(order_id)
        using = 'default'
        with transaction.atomic(using=using):
            order = Order._base_manager.using(using).select_for_update().filter(pk=order_id).first()
            if order is None:
                continue
            if (
                order.payment_method != Order.PaymentMethod.RAZORPAY
                or order.status != Order.Status.PENDING_PAYMENT
                or order.payment_status not in {
                    Order.PaymentStatus.PENDING,
                    Order.PaymentStatus.FAILED,
                }
                or PaymentEvent.objects.using(using).filter(order_id=order.pk).exists()
                or PaymentAttempt.objects.using(using).filter(
                    order_id=order.pk,
                    status__in={
                        PaymentAttempt.Status.AUTHORIZED,
                        PaymentAttempt.Status.CAPTURED,
                    },
                ).exists()
            ):
                # A reservation attached to a paid, authorized, captured, or
                # otherwise non-pending order is inconsistent and needs
                # reconciliation. Never release stock based on that state.
                continue
            item_rows, products = _lock_order_products(order, using=using)
            reservations = list(
                InventoryReservation._base_manager.using(using).select_for_update()
                .filter(order_item__order_id=order.pk)
                .order_by('order_item__product_id', 'pk')
            )
            due = [
                row for row in reservations
                if row.status == InventoryReservation.Status.ACTIVE and row.expires_at <= now
            ]
            if not due:
                continue
            changed = 0
            # All line reservations belong to one checkout and share one expiry.
            # Once any is due, release every active line before expiring the order.
            for reservation in reservations:
                if reservation.status != InventoryReservation.Status.ACTIVE:
                    continue
                product_id = reservation.order_item.product_id
                changed += int(_release_reservation_locked(
                    reservation,
                    product=products[product_id],
                    actor=None,
                    reason='The online payment reservation expired.',
                    movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
                    status=InventoryReservation.Status.EXPIRED,
                    using=using,
                ))
            if changed and order.status == Order.Status.PENDING_PAYMENT:
                order.transition_to(
                    Order.Status.EXPIRED,
                    source=OrderStatusHistory.ActorType.SYSTEM,
                    reason='Online stock reservation expired.',
                    idempotency_key=uuid5(reservations[0].idempotency_key, 'order-expiry'),
                )
            expired += changed
    return expired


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


def create_order_refund_requests_locked(*, order, actor, reason, idempotency_key, using):
    """Queue outstanding refunds for captured online payments during cancellation."""
    if order.payment_method != Order.PaymentMethod.RAZORPAY:
        return False
    captures = list(
        PaymentEvent.objects.using(using).select_for_update()
        .filter(order=order)
        .order_by('pk')
    )
    has_outstanding = False
    for capture in captures:
        if capture.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED:
            continue
        refund_key = uuid5(idempotency_key, f'cancel-refund-{capture.pk}')
        _refund_for_capture_locked(
            capture=capture,
            amount=capture.amount,
            reason_code=Refund.ReasonCode.ORDER_CANCELLED,
            reason=reason,
            idempotency_key=refund_key,
            requested_by=actor,
            using=using,
        )
        has_outstanding = has_outstanding or Refund.objects.using(using).filter(
            payment_event=capture,
            status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING, Refund.Status.FAILED),
        ).exists()
    return has_outstanding


def _record_verified_online_payment_transaction(*, order_id, provider_reference, verified_at=None,
                                                 idempotency_key=None, provider_event_id=None,
                                                 captured_amount=None, payment_attempt_id=None):
    """Persist a trusted verifier's capture and either commit stock or queue refund.

    This service does not contact or authenticate a payment provider. Only a
    future backend verifier may call it with verified provider data.
    """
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


def restore_or_release_order_inventory_locked(*, order, actor, reason,
                                              idempotency_key, using):
    """Cancellation hook called with the order row locked, before status update."""
    item_rows, products = _lock_order_products(order, using=using)
    reservations = list(
        InventoryReservation._base_manager.using(using).select_for_update()
        .filter(order_item__order_id=order.pk).order_by('order_item__product_id', 'pk')
    )
    reservations_by_item = {row.order_item_id: row for row in reservations}
    for item in item_rows:
        product = products[item['product_id']]
        reservation = reservations_by_item.get(item['id'])
        if reservation and reservation.status == InventoryReservation.Status.ACTIVE:
            _release_reservation_locked(
                reservation,
                product=product,
                actor=actor,
                reason='Reservation released because the order was cancelled. ' + reason,
                movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
                status=InventoryReservation.Status.RELEASED,
                using=using,
            )
        committed = InventoryMovement.objects.using(using).filter(
            order_item_id=item['id'],
            movement_type__in=(
                InventoryMovement.Type.SALE_COMMIT,
                InventoryMovement.Type.RESERVATION_COMMIT,
            ),
        ).exists()
        restored = InventoryMovement.objects.using(using).filter(
            order_item_id=item['id'],
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists()
        if committed and not restored:
            _movement(
                product=product,
                movement_type=InventoryMovement.Type.SALE_RESTORE,
                quantity=item['quantity'],
                physical_delta=item['quantity'],
                reason_code='pre_dispatch_cancellation',
                reason=reason,
                actor=actor,
                order_item=OrderItem.objects.using(using).get(pk=item['id']),
                reservation=reservation if reservation and reservation.status == InventoryReservation.Status.COMMITTED else None,
                idempotency_key=uuid5(idempotency_key, f'restore-{item["id"]}'),
                using=using,
            )


def move_inventory_to_restricted_bucket(*, product_id, quantity, bucket,
                                       actor=None, reason, idempotency_key=None):
    """Move available units into quarantine or non-saleable inventory."""
    if bucket not in {'quarantined_quantity', 'non_saleable_quantity'}:
        raise ValidationError({'bucket': 'Use a supported restricted inventory bucket.'})
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValidationError({'quantity': 'Quantity must be a positive integer.'})
    using = 'default'
    with transaction.atomic(using=using):
        product = Product._base_manager.using(using).select_for_update().get(pk=product_id)
        locked_actor = _locked_actor(actor, using=using)
        if quantity > product.available_stock:
            raise ValidationError({'quantity': 'Restricted quantity exceeds available stock.'})
        movement_type = (
            InventoryMovement.Type.QUARANTINE
            if bucket == 'quarantined_quantity'
            else InventoryMovement.Type.NON_SALEABLE
        )
        delta_key = 'quarantined_delta' if bucket == 'quarantined_quantity' else 'non_saleable_delta'
        return _movement(
            product=product,
            movement_type=movement_type,
            quantity=quantity,
            **{delta_key: quantity},
            reason_code='inventory_restricted',
            reason=reason,
            actor=locked_actor,
            idempotency_key=idempotency_key,
            using=using,
        )


def release_restricted_inventory(*, product_id, quantity, bucket, actor=None,
                                 reason, idempotency_key=None):
    if bucket not in {'quarantined_quantity', 'non_saleable_quantity'}:
        raise ValidationError({'bucket': 'Use a supported restricted inventory bucket.'})
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValidationError({'quantity': 'Quantity must be a positive integer.'})
    using = 'default'
    with transaction.atomic(using=using):
        product = Product._base_manager.using(using).select_for_update().get(pk=product_id)
        locked_actor = _locked_actor(actor, using=using)
        current = getattr(product, bucket)
        if quantity > current:
            raise ValidationError({'quantity': 'Release quantity exceeds the restricted bucket.'})
        is_quarantine = bucket == 'quarantined_quantity'
        return _movement(
            product=product,
            movement_type=(InventoryMovement.Type.QUARANTINE_RELEASE if is_quarantine else InventoryMovement.Type.NON_SALEABLE_RELEASE),
            quantity=quantity,
            quarantined_delta=-quantity if is_quarantine else 0,
            non_saleable_delta=-quantity if not is_quarantine else 0,
            reason_code='inventory_restriction_released',
            reason=reason,
            actor=locked_actor,
            idempotency_key=idempotency_key,
            using=using,
        )
