from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from catalog.constants import MAX_CART_ITEM_QUANTITY

class InventoryReservationQuerySet(models.QuerySet):
    CONTROLLED_FIELDS = {
        'order_item', 'order_item_id', 'quantity', 'status', 'expires_at',
        'resolved_at',
    }

    def update(self, **kwargs):
        if self.CONTROLLED_FIELDS.intersection(kwargs):
            raise ValidationError('Reservations must be changed through inventory services.')
        return super().update(**kwargs)

    def delete(self):
        raise ValidationError('Inventory reservations are retained as audit records.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Reservations must be created through inventory services.')


class InventoryReservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        COMMITTED = 'committed', 'Committed'
        RELEASED = 'released', 'Released'
        EXPIRED = 'expired', 'Expired'

    order_item = models.OneToOneField(
        'orders.OrderItem',
        on_delete=models.PROTECT,
        related_name='inventory_reservation',
    )
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_CART_ITEM_QUANTITY)],
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    expires_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = InventoryReservationQuerySet.as_manager()

    class Meta:
        db_table = 'catalog_inventoryreservation'
        ordering = ('expires_at', 'id')
        indexes = [
            models.Index(fields=('status', 'expires_at'), name='cat_inv_res_status_exp_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0) & Q(quantity__lte=MAX_CART_ITEM_QUANTITY),
                name='catalog_inv_res_quantity_range',
            ),
            models.CheckConstraint(
                condition=Q(status__in=['active', 'committed', 'released', 'expired']),
                name='catalog_inv_res_status_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F('created_at')),
                name='catalog_inv_res_expiry_after_create',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(status='active') & Q(resolved_at__isnull=True))
                    | (~Q(status='active') & Q(resolved_at__isnull=False))
                ),
                name='catalog_inv_res_resolution_consistent',
            ),
        ]

    def clean(self):
        super().clean()
        if self.order_item_id:
            from orders.models import Order

            order = self.order_item.order
            if order.payment_method != Order.PaymentMethod.RAZORPAY:
                raise ValidationError({'order_item': 'Only online orders may reserve stock.'})
            if self.quantity != self.order_item.quantity:
                raise ValidationError({'quantity': 'Reservation quantity must match its order item.'})

    def save(self, *args, **kwargs):
        if not getattr(self, '_inventory_service_authorized', False):
            raise ValidationError('Reservations must be written through inventory services.')
        if not self._state.adding:
            raise ValidationError('Reservation updates must use the controlled inventory service.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Inventory reservations are retained as audit records.')

    def __str__(self):
        return f'Reservation {self.pk} for order item {self.order_item_id}'


class InventoryMovementQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Inventory movements are append-only.')

    def delete(self):
        raise ValidationError('Inventory movements are append-only.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Inventory movements must be appended individually.')


class InventoryMovement(models.Model):
    class Type(models.TextChoices):
        STOCK_RECEIPT = 'stock_receipt', 'Stock receipt'
        STOCK_ADJUSTMENT = 'stock_adjustment', 'Stock adjustment'
        SALE_COMMIT = 'sale_commit', 'Sale committed'
        SALE_RESTORE = 'sale_restore', 'Sale restored'
        RESERVATION_HOLD = 'reservation_hold', 'Reservation held'
        RESERVATION_RELEASE = 'reservation_release', 'Reservation released'
        RESERVATION_COMMIT = 'reservation_commit', 'Reservation committed'
        QUARANTINE = 'quarantine', 'Moved to quarantine'
        QUARANTINE_RELEASE = 'quarantine_release', 'Released from quarantine'
        NON_SALEABLE = 'non_saleable', 'Moved to non-saleable stock'
        NON_SALEABLE_RELEASE = 'non_saleable_release', 'Released from non-saleable stock'

    product = models.ForeignKey(
        'catalog.Product',
        on_delete=models.PROTECT,
        related_name='inventory_movements',
    )
    order_item = models.ForeignKey(
        'orders.OrderItem',
        on_delete=models.PROTECT,
        related_name='inventory_movements',
        null=True,
        blank=True,
    )
    reservation = models.ForeignKey(
        InventoryReservation,
        on_delete=models.PROTECT,
        related_name='movements',
        null=True,
        blank=True,
    )
    movement_type = models.CharField(max_length=24, choices=Type.choices)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    physical_delta = models.IntegerField(default=0)
    reserved_delta = models.IntegerField(default=0)
    quarantined_delta = models.IntegerField(default=0)
    non_saleable_delta = models.IntegerField(default=0)
    reason_code = models.CharField(max_length=80)
    reason = models.TextField(blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='inventory_movements',
        null=True,
        blank=True,
    )
    idempotency_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = InventoryMovementQuerySet.as_manager()

    class Meta:
        db_table = 'catalog_inventorymovement'
        ordering = ('created_at', 'id')
        indexes = [
            models.Index(fields=('product', 'created_at'), name='cat_inv_move_product_time_idx'),
            models.Index(fields=('order_item', 'movement_type'), name='cat_inv_move_item_type_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name='catalog_inv_move_quantity_positive',
            ),
            models.CheckConstraint(
                condition=Q(movement_type__in=[
                    'stock_receipt', 'stock_adjustment', 'sale_commit',
                    'sale_restore', 'reservation_hold', 'reservation_release',
                    'reservation_commit', 'quarantine', 'quarantine_release',
                    'non_saleable', 'non_saleable_release',
                ]),
                name='catalog_inv_move_type_valid',
            ),
            models.CheckConstraint(
                condition=~Q(
                    physical_delta=0,
                    reserved_delta=0,
                    quarantined_delta=0,
                    non_saleable_delta=0,
                ),
                name='catalog_inv_move_nonzero_delta',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(movement_type='stock_receipt')
                     & Q(physical_delta=models.F('quantity'))
                     & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='stock_adjustment')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='sale_commit')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='sale_restore')
                       & Q(physical_delta=models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_hold')
                       & Q(physical_delta=0, reserved_delta=models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_release')
                       & Q(physical_delta=0, reserved_delta=-models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_commit')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=-models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='quarantine')
                       & Q(physical_delta=0, reserved_delta=0)
                       & Q(quarantined_delta=models.F('quantity'), non_saleable_delta=0))
                    | (Q(movement_type='quarantine_release')
                       & Q(physical_delta=0, reserved_delta=0)
                       & Q(quarantined_delta=-models.F('quantity'), non_saleable_delta=0))
                    | (Q(movement_type='non_saleable')
                       & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0)
                       & Q(non_saleable_delta=models.F('quantity')))
                    | (Q(movement_type='non_saleable_release')
                       & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0)
                       & Q(non_saleable_delta=-models.F('quantity')))
                ),
                name='catalog_inv_move_delta_type',
            ),
            models.CheckConstraint(
                condition=(
                    (Q(movement_type__in=(
                        'stock_receipt', 'stock_adjustment', 'quarantine',
                        'quarantine_release', 'non_saleable',
                        'non_saleable_release',
                    )) & Q(order_item__isnull=True, reservation__isnull=True))
                    | (Q(movement_type='sale_commit')
                       & Q(order_item__isnull=False, reservation__isnull=True))
                    | (Q(movement_type='sale_restore')
                       & Q(order_item__isnull=False))
                    | (Q(movement_type__in=(
                        'reservation_hold', 'reservation_release', 'reservation_commit',
                    )) & Q(order_item__isnull=False, reservation__isnull=False))
                ),
                name='catalog_inv_move_links_valid',
            ),
            models.UniqueConstraint(
                fields=('order_item',),
                condition=Q(movement_type__in=('sale_commit', 'reservation_commit')),
                name='catalog_inv_move_item_once',
            ),
            models.UniqueConstraint(
                fields=('order_item',),
                condition=Q(movement_type='sale_restore'),
                name='catalog_inv_move_restore_once',
            ),
            models.UniqueConstraint(
                fields=('reservation', 'movement_type'),
                condition=Q(movement_type__in=(
                    'reservation_hold', 'reservation_release', 'reservation_commit',
                )),
                name='catalog_inv_move_res_once',
            ),
        ]

    def clean(self):
        super().clean()
        deltas = (
            self.physical_delta,
            self.reserved_delta,
            self.quarantined_delta,
            self.non_saleable_delta,
        )
        if not any(deltas):
            raise ValidationError({'physical_delta': 'A movement must change at least one stock bucket.'})
        if self.order_item_id and self.product_id != self.order_item.product_id:
            raise ValidationError({'product': 'Movement product must match the order item.'})
        if self.reservation_id:
            if (
                self.order_item_id
                and self.reservation.order_item_id != self.order_item_id
            ):
                raise ValidationError({'reservation': 'Movement reservation must belong to its order item.'})
            reservation_product_id = self.reservation.order_item.product_id
            if self.product_id != reservation_product_id:
                raise ValidationError({'product': 'Movement product must match the reservation.'})
        expected_deltas = {
            self.Type.STOCK_RECEIPT: (self.quantity, 0, 0, 0),
            self.Type.SALE_COMMIT: (-self.quantity, 0, 0, 0),
            self.Type.SALE_RESTORE: (self.quantity, 0, 0, 0),
            self.Type.RESERVATION_HOLD: (0, self.quantity, 0, 0),
            self.Type.RESERVATION_RELEASE: (0, -self.quantity, 0, 0),
            self.Type.RESERVATION_COMMIT: (-self.quantity, -self.quantity, 0, 0),
            self.Type.QUARANTINE: (0, 0, self.quantity, 0),
            self.Type.QUARANTINE_RELEASE: (0, 0, -self.quantity, 0),
            self.Type.NON_SALEABLE: (0, 0, 0, self.quantity),
            self.Type.NON_SALEABLE_RELEASE: (0, 0, 0, -self.quantity),
        }
        if self.movement_type in expected_deltas and deltas != expected_deltas[self.movement_type]:
            raise ValidationError({'movement_type': 'Movement deltas do not match its movement type and quantity.'})
        if self.movement_type == self.Type.STOCK_ADJUSTMENT and (
            self.physical_delta != -self.quantity
            or any((self.reserved_delta, self.quarantined_delta, self.non_saleable_delta))
        ):
            raise ValidationError({'movement_type': 'A stock adjustment must reduce physical stock by its quantity.'})

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Inventory movements are append-only.')
        if not getattr(self, '_inventory_service_authorized', False):
            raise ValidationError('Inventory movements must be recorded through inventory services.')
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Inventory movements are append-only.')

    def __str__(self):
        return f'{self.movement_type} {self.quantity} for product {self.product_id}'


