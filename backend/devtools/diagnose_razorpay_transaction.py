"""Read-only diagnostic for one Razorpay transaction.

Run from the backend directory with the project's configured Django settings:
    python manage.py shell -c "exec(open('devtools/diagnose_razorpay_transaction.py', encoding='utf-8').read())"

All ORM queries below are SELECTs. The sole raw SQL statement sets the current
PostgreSQL transaction to read-only before any diagnostic query is issued.
Sensitive customer data, secrets, signatures, webhook payloads/fingerprints,
free-text notes, and idempotency keys are deliberately omitted.
"""

from django.db import connections, transaction
from django.db.models import Q

from apps.products.models import (
    Product,
)
from apps.payments.models import (
    PaymentAttempt,
    PaymentEvent,
    PaymentProviderOperation,
    RazorpayWebhookEvent,
    Refund,
)
from apps.inventory.models import InventoryMovement, InventoryReservation
from apps.orders.models import Order, OrderItem


DATABASE = "default"
ORDER_NUMBER = "9de5e2d3-1841-41a0-96a8-f30ef5fdf606"
RAZORPAY_ORDER_ID = "order_UCRJOXagP0fEIi"
RAZORPAY_PAYMENT_ID = "pay_UCRMqoSgSKOjjk"


def rows(queryset, fields):
    """Materialize only explicitly approved diagnostic fields."""
    return list(queryset.values(*fields))


connection = connections[DATABASE]
if connection.vendor != "postgresql":
    raise RuntimeError("This diagnostic requires PostgreSQL; no queries were run.")

with transaction.atomic(using=DATABASE):
    # Must remain the first SQL statement issued inside this transaction.
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")

    orders = rows(
        Order.objects.using(DATABASE).filter(order_number=ORDER_NUMBER),
        (
            "id", "order_number", "status", "payment_method", "payment_status",
            "currency", "items_subtotal_inclusive", "shipping_amount_inclusive",
            "payable_total_inclusive", "created_at", "confirmed_at", "cancelled_at",
            "expired_at", "payment_verified_at",
        ),
    )
    order_ids = [row["id"] for row in orders]

    attempts = rows(
        PaymentAttempt.objects.using(DATABASE).filter(
            Q(order_id__in=order_ids) | Q(provider_order_id=RAZORPAY_ORDER_ID)
        ).distinct(),
        (
            "id", "order_id", "attempt_number", "provider", "provider_order_id",
            "amount", "currency", "status", "created_at", "updated_at",
        ),
    )
    attempt_ids = [row["id"] for row in attempts]
    related_order_ids = sorted(set(order_ids + [row["order_id"] for row in attempts]))

    payment_events = rows(
        PaymentEvent.objects.using(DATABASE).filter(
            Q(order_id__in=related_order_ids)
            | Q(provider_capture_id=RAZORPAY_PAYMENT_ID)
        ).distinct(),
        (
            "id", "order_id", "attempt_id", "provider", "provider_event_id",
            "provider_capture_id", "amount", "currency", "captured_at",
            "processing_status", "received_at",
        ),
    )
    payment_event_ids = [row["id"] for row in payment_events]

    webhook_events = rows(
        RazorpayWebhookEvent.objects.using(DATABASE).filter(
            Q(order_id__in=related_order_ids)
            | Q(attempt_id__in=attempt_ids)
            | Q(payment_event_id__in=payment_event_ids)
            | Q(provider_order_id=RAZORPAY_ORDER_ID)
            | Q(provider_payment_id=RAZORPAY_PAYMENT_ID)
        ).distinct(),
        (
            "id", "provider_event_id", "event_type", "provider_payment_id",
            "provider_order_id", "provider_refund_id", "amount_paise", "currency",
            "occurred_at", "status", "processing_attempt_count", "safe_error_code",
            "order_id", "attempt_id", "payment_event_id", "refund_id",
            "received_at", "processed_at",
        ),
    )
    webhook_refund_ids = [
        row["provider_refund_id"] for row in webhook_events if row["provider_refund_id"]
    ]

    refunds = rows(
        Refund.objects.using(DATABASE).filter(
            Q(order_id__in=related_order_ids)
            | Q(payment_event_id__in=payment_event_ids)
            | Q(provider_refund_id__in=webhook_refund_ids)
        ).distinct(),
        (
            "id", "order_id", "payment_event_id", "provider", "provider_refund_id",
            "amount", "currency", "status", "reason_code", "created_at",
            "updated_at", "completed_at",
        ),
    )
    refund_ids = [row["id"] for row in refunds]

    provider_operations = rows(
        PaymentProviderOperation.objects.using(DATABASE).filter(
            Q(payment_attempt_id__in=attempt_ids) | Q(refund_id__in=refund_ids)
        ).distinct(),
        (
            "id", "operation_type", "payment_attempt_id", "refund_id", "status",
            "provider_reference_id", "attempt_count", "safe_error_code",
            "created_at", "updated_at",
        ),
    )

    order_items = rows(
        OrderItem.objects.using(DATABASE).filter(order_id__in=related_order_ids),
        (
            "id", "order_id", "product_id", "product_name_snapshot",
            "unit_price_inclusive", "quantity", "line_total_inclusive", "created_at",
        ),
    )
    order_item_ids = [row["id"] for row in order_items]

    reservations = rows(
        InventoryReservation.objects.using(DATABASE).filter(
            order_item_id__in=order_item_ids
        ),
        (
            "id", "order_item_id", "quantity", "status", "expires_at",
            "resolved_at", "created_at", "updated_at",
        ),
    )
    reservation_ids = [row["id"] for row in reservations]

    inventory_movements = rows(
        InventoryMovement.objects.using(DATABASE).filter(
            Q(order_item_id__in=order_item_ids)
            | Q(reservation_id__in=reservation_ids)
        ).distinct(),
        (
            "id", "product_id", "order_item_id", "reservation_id", "movement_type",
            "quantity", "physical_delta", "reserved_delta", "quarantined_delta",
            "non_saleable_delta", "reason_code", "created_at",
        ),
    )

    product_ids = sorted({row["product_id"] for row in order_items})
    products = list(
        Product.objects.using(DATABASE).filter(id__in=product_ids).only(
            "id", "stock_quantity", "reserved_quantity", "quarantined_quantity",
            "non_saleable_quantity",
        )
    )
    product_inventory = [
        {
            "id": product.id,
            "stock_quantity": product.stock_quantity,
            "reserved_quantity": product.reserved_quantity,
            "quarantined_quantity": product.quarantined_quantity,
            "non_saleable_quantity": product.non_saleable_quantity,
            "available_stock": product.available_stock,
        }
        for product in products
    ]

    print("ORDER", orders or "No order found for the supplied order number.")
    print("PAYMENT_ATTEMPTS", attempts or "No matching payment attempts.")
    print("PAYMENT_EVENTS", payment_events or "No matching payment events.")
    print("REFUNDS", refunds or "No matching refunds.")
    print("PAYMENT_PROVIDER_OPERATIONS", provider_operations or "No matching provider operations.")
    print("RAZORPAY_WEBHOOK_EVENTS", webhook_events or "No matching webhook events.")
    print("ORDER_ITEMS", order_items or "No matching order items.")
    print("INVENTORY_RESERVATIONS", reservations or "No matching reservations.")
    print("INVENTORY_MOVEMENTS", inventory_movements or "No matching inventory movements.")
    print("PRODUCT_INVENTORY", product_inventory or "No related products found.")
