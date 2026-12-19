"""Transactional order and inventory operations.

Payment-provider communication is deliberately outside this module. The online
payment entry point accepts only a provider reference supplied by a future
backend verifier; it must never be called with unverified client data.
"""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from common.money import CENT, _money
from .constants import MAX_CART_ITEM_QUANTITY, MAX_COD_ORDER_TOTAL, ONLINE_STOCK_RESERVATION_MINUTES
from orders.models import Order, OrderItem, OrderStatusHistory

from .models import (
    CommerceConfiguration,
    Product,
)
from payments.models import PaymentAttempt
from inventory.models import InventoryMovement, InventoryReservation
from .pricing import calculate_product_price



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
    from inventory.services import _lock_products, _movement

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

    prices_by_id = {
        product_id: calculate_product_price(
            product_by_id[product_id].price,
            product_by_id[product_id].discount_percentage,
        )
        for product_id in quantities
    }
    subtotal = sum(
        (prices_by_id[product_id].selling_price * quantity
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
            original_unit_price_inclusive=prices_by_id[product_id].original_price,
            discount_percentage_snapshot=prices_by_id[product_id].discount_percentage,
            unit_price_inclusive=prices_by_id[product_id].selling_price,
            quantity=quantity,
            line_total_inclusive=(prices_by_id[product_id].selling_price * quantity).quantize(CENT),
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
