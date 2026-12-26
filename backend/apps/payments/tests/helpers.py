from decimal import Decimal
from uuid import uuid4

from apps.products.pricing import calculate_product_price
from apps.products.services import _snapshots
from apps.orders.models import Order, OrderItem, OrderStatusHistory
from apps.payments.models import PaymentAttempt


def create_legacy_pending_order(*, customer, address, product, quantity=1,
                                shipping=Decimal('0.00')):
    """Build the pre-CheckoutIntent Order state used by legacy-payment tests."""
    price = calculate_product_price(product.price, product.discount_percentage)
    subtotal = (price.selling_price * quantity).quantize(Decimal('0.01'))
    order = Order(
        customer=customer,
        delivery_address=address,
        **_snapshots(customer, address),
        status=Order.Status.PENDING_PAYMENT,
        payment_method=Order.PaymentMethod.RAZORPAY,
        payment_status=Order.PaymentStatus.PENDING,
        items_subtotal_inclusive=subtotal,
        shipping_amount_inclusive=shipping,
        payable_total_inclusive=subtotal + shipping,
    )
    order._defer_creation_history = True
    order.save()
    item = OrderItem(
        order=order,
        product=product,
        product_name_snapshot=product.name,
        original_unit_price_inclusive=price.original_price,
        discount_percentage_snapshot=price.discount_percentage,
        unit_price_inclusive=price.selling_price,
        quantity=quantity,
        line_total_inclusive=subtotal,
    )
    item.save()
    order._validate_item_snapshot_total()
    history = OrderStatusHistory(
        order=order,
        previous_status=None,
        new_status=Order.Status.PENDING_PAYMENT,
        actor=customer,
        actor_type=OrderStatusHistory.ActorType.CUSTOMER,
        reason_code='legacy_pending_order_fixture',
        reason='Represents an Order created by the legacy online checkout flow.',
        idempotency_key=uuid4(),
    )
    history._order_transition_authorized = True
    history.save()
    PaymentAttempt.objects.create(
        order=order,
        attempt_number=1,
        amount=order.payable_total_inclusive,
        currency=order.currency,
    )
    return order
