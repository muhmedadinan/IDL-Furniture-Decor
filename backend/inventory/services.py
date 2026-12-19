"""Transactional inventory ledger, reservation, and stock restoration services."""

from uuid import uuid4, uuid5

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from catalog.models import Category, Product
from payments.models import PaymentAttempt, PaymentEvent
from orders.models import Order, OrderItem, OrderStatusHistory
from .models import InventoryMovement, InventoryReservation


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
