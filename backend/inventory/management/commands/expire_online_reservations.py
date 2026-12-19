"""Expire due online payment reservations through the inventory service."""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from payments.models import (
    PaymentAttempt,
    PaymentEvent,
)
from inventory.models import InventoryReservation
from inventory.services import expire_online_reservations
from orders.models import Order


class Command(BaseCommand):
    help = "Release expired online payment reservations and report exceptions."

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            help="Maximum order groups to inspect per invocation (default: 100).",
        )

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if batch_size < 1:
            raise CommandError("--batch-size must be a positive integer.")

        now = timezone.now()
        due = InventoryReservation.objects.filter(
            status=InventoryReservation.Status.ACTIVE,
            expires_at__lte=now,
        )
        due_order_ids = list(
            due.order_by("order_item__order_id")
            .values_list("order_item__order_id", flat=True)
            .distinct()[:batch_size]
        )
        stats = {
            "processed_orders": 0,
            "released_reservations": 0,
            "skipped_orders": 0,
            "failed_orders": 0,
            "reconciliation_required_orders": 0,
        }

        for order_id in due_order_ids:
            order = Order._base_manager.filter(pk=order_id).first()
            has_capture = PaymentEvent.objects.filter(order_id=order_id).exists()
            has_protected_attempt = PaymentAttempt.objects.filter(
                order_id=order_id,
                status__in={
                    PaymentAttempt.Status.AUTHORIZED,
                    PaymentAttempt.Status.CAPTURED,
                },
            ).exists()
            eligible = bool(
                order
                and order.payment_method == Order.PaymentMethod.RAZORPAY
                and order.status == Order.Status.PENDING_PAYMENT
                and order.payment_status in {
                    Order.PaymentStatus.PENDING,
                    Order.PaymentStatus.FAILED,
                }
                and not has_capture
                and not has_protected_attempt
            )
            if not eligible:
                stats["reconciliation_required_orders"] += 1
                self.stderr.write(
                    f"Order {order_id}: active expired reservation requires manual reconciliation."
                )
                continue

            try:
                released = expire_online_reservations(
                    now=now,
                    batch_size=batch_size,
                    order_ids=[order_id],
                )
            except Exception as exc:
                stats["failed_orders"] += 1
                self.stderr.write(
                    f"Order {order_id}: expiry failed ({type(exc).__name__}); processing will continue."
                )
                continue

            if released:
                stats["processed_orders"] += 1
                stats["released_reservations"] += released
                continue

            # Another worker may have resolved this order while this command
            # was running. If due reservations remain, state changed into an
            # ineligible condition and must be reviewed rather than released.
            if due.filter(order_item__order_id=order_id).exists():
                stats["reconciliation_required_orders"] += 1
                self.stderr.write(
                    f"Order {order_id}: reservation state changed; manual reconciliation is required."
                )
            else:
                stats["skipped_orders"] += 1

        self.stdout.write(
            "Reservation expiry summary: "
            f"processed_orders={stats['processed_orders']}, "
            f"released_reservations={stats['released_reservations']}, "
            f"skipped_orders={stats['skipped_orders']}, "
            f"failed_orders={stats['failed_orders']}, "
            f"reconciliation_required_orders={stats['reconciliation_required_orders']}."
        )
        if stats["failed_orders"] or stats["reconciliation_required_orders"]:
            raise CommandError(
                "Reservation expiry completed with failures or records requiring reconciliation."
            )
