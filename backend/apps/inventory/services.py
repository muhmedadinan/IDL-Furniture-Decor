"""Transactional stock ledger and restoration services."""

from uuid import uuid4, uuid5

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.category.models import Category
from apps.products.models import Product
from apps.orders.models import Order, OrderItem, OrderStatusHistory
from .models import InventoryMovement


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
              quarantined_delta=0, non_saleable_delta=0,
              reason_code, reason='', actor=None, order_item=None,
              idempotency_key=None, using):
    key = idempotency_key or uuid4()
    existing = InventoryMovement.objects.using(using).filter(idempotency_key=key).first()
    expected = (
        product.pk, movement_type, quantity, physical_delta,
        quarantined_delta, non_saleable_delta, getattr(order_item, 'pk', None),
        getattr(actor, 'pk', None),
    )
    if existing:
        actual = (
            existing.product_id, existing.movement_type, existing.quantity,
            existing.physical_delta, existing.quarantined_delta,
            existing.non_saleable_delta, existing.order_item_id, existing.actor_id,
        )
        if actual != expected:
            raise ValidationError({'idempotency_key': 'This inventory key conflicts with an earlier movement.'})
        return existing

    updated = Product._base_manager.using(using).filter(pk=product.pk).update(
        stock_quantity=F('stock_quantity') + physical_delta,
        quarantined_quantity=F('quarantined_quantity') + quarantined_delta,
        non_saleable_quantity=F('non_saleable_quantity') + non_saleable_delta,
    )
    if not updated:
        raise ValidationError({'product': 'The inventory product no longer exists.'})
    product.refresh_from_db(using=using)
    movement = InventoryMovement(
        product=product,
        order_item=order_item,
        movement_type=movement_type,
        quantity=quantity,
        physical_delta=physical_delta,
        reserved_delta=0,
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


def restore_or_release_order_inventory_locked(*, order, actor, reason,
                                              idempotency_key, using):
    """Restore only stock already committed to a legacy or current Order."""
    item_rows, products = _lock_order_products(order, using=using)
    for item in item_rows:
        product = products[item['product_id']]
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
                idempotency_key=uuid5(idempotency_key, f'restore-{item["id"]}'),
                using=using,
            )


def restore_return_item_inventory_locked(*, order_item, quantity, actor, reason,
                                         idempotency_key, using):
    """Restore accepted saleable units for one approved return item idempotently.

    Uses ``Product._base_manager`` so soft-deleted or unpublished historical
    products can still record physical stock restoration without becoming
    purchasable again. Requires a prior ``SALE_COMMIT`` or
    ``RESERVATION_COMMIT`` ledger entry so uncommitted legacy items never
    inflate sellable stock.
    """
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ValidationError({'quantity': 'Return restoration quantity must be a positive integer.'})
    if quantity > order_item.quantity:
        raise ValidationError({
            'quantity': 'Return restoration quantity cannot exceed the purchased order item quantity.'
        })

    product = Product._base_manager.using(using).select_for_update().get(
        pk=order_item.product_id,
    )
    committed = InventoryMovement.objects.using(using).filter(
        order_item_id=order_item.pk,
        movement_type__in=(
            InventoryMovement.Type.SALE_COMMIT,
            InventoryMovement.Type.RESERVATION_COMMIT,
        ),
    ).exists()
    if not committed:
        return None

    already_restored = InventoryMovement.objects.using(using).filter(
        order_item_id=order_item.pk,
        movement_type=InventoryMovement.Type.SALE_RESTORE,
    ).exists()
    if already_restored:
        existing_by_key = InventoryMovement.objects.using(using).filter(
            idempotency_key=idempotency_key,
        ).first()
        if existing_by_key is not None:
            return _movement(
                product=product,
                movement_type=InventoryMovement.Type.SALE_RESTORE,
                quantity=quantity,
                physical_delta=quantity,
                reason_code='approved_return_saleable',
                reason=reason,
                actor=actor,
                order_item=order_item,
                idempotency_key=idempotency_key,
                using=using,
            )
        raise ValidationError({'inventory': 'Stock for this order item has already been restored.'})

    return _movement(
        product=product,
        movement_type=InventoryMovement.Type.SALE_RESTORE,
        quantity=quantity,
        physical_delta=quantity,
        reason_code='approved_return_saleable',
        reason=reason,
        actor=actor,
        order_item=order_item,
        idempotency_key=idempotency_key,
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
