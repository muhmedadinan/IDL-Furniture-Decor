from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from accounts.models import Address, User
from cart.models import Cart, CartItem
from orders.models import Order
from inventory.models import InventoryMovement, InventoryReservation
from catalog.models import (
    Category,
    CommerceConfiguration,
    Product,
)
from payments.models import PaymentAttempt, PaymentEvent, Refund
from payments.services import record_verified_online_payment
from orders.services import create_order_from_cart


class ReservationExpiryCommandTests(TestCase):
    def setUp(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={"shipping_amount_inclusive": Decimal("50.00")},
        )
        self.category = Category.objects.create(name="Expiry Command Category")
        self.product = Product.objects.create(
            name="Expiry Command Product",
            price=Decimal("100.00"),
            category=self.category,
            stock_quantity=100,
            maximum_quantity_per_customer=10,
            is_published=True,
        )

    def create_online_order(self, suffix):
        customer = User.objects.create_user(
            username=f"expiry-command-{suffix}",
            email=f"expiry-command-{suffix}@example.com",
            password="CustomerPassword123!",
            role="customer",
        )
        address = Address.objects.create(
            user=customer,
            full_name="Expiry Command Buyer",
            phone_number="9876543210",
            address_line_1="20 Expiry Road",
            city="Kochi",
            state="Kerala",
            postal_code="682001",
            country="India",
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)
        order = create_order_from_cart(
            customer=customer,
            delivery_address=address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )
        return order, order.items.get().inventory_reservation

    def run_command(self, *, at=None):
        output = StringIO()
        errors = StringIO()
        if at is None:
            call_command("expire_online_reservations", stdout=output, stderr=errors)
        else:
            with patch(
                "inventory.management.commands.expire_online_reservations.timezone.now",
                return_value=at,
            ):
                call_command("expire_online_reservations", stdout=output, stderr=errors)
        return output.getvalue(), errors.getvalue()

    def expire_reservation_at(self, reservation, expires_at):
        InventoryReservation._base_manager.filter(pk=reservation.pk).update(
            created_at=expires_at - timedelta(minutes=15),
            expires_at=expires_at,
        )
        return expires_at

    def test_reservation_before_expiry_is_not_released(self):
        order, reservation = self.create_online_order("before")
        output, _ = self.run_command(at=reservation.expires_at - timedelta(microseconds=1))

        reservation.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(reservation.status, InventoryReservation.Status.ACTIVE)
        self.assertEqual(self.product.reserved_quantity, 1)
        self.assertIn("processed_orders=0", output)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
        ).exists())

    def test_reservation_exactly_at_expiry_is_released(self):
        order, reservation = self.create_online_order("exact")
        output, _ = self.run_command(at=reservation.expires_at)

        reservation.refresh_from_db()
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(reservation.status, InventoryReservation.Status.EXPIRED)
        self.assertEqual(order.status, Order.Status.EXPIRED)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertIn("released_reservations=1", output)

    def test_reservation_after_expiry_is_released_with_an_audit_movement(self):
        order, reservation = self.create_online_order("after")
        self.expire_reservation_at(reservation, timezone.now() - timedelta(seconds=1))

        self.run_command()

        reservation.refresh_from_db()
        self.product.refresh_from_db()
        movement = InventoryMovement.objects.get(
            reservation=reservation,
            movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
        )
        self.assertEqual(reservation.status, InventoryReservation.Status.EXPIRED)
        self.assertEqual(movement.reserved_delta, -1)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertEqual(self.product.stock_quantity, 100)
        self.assertEqual(order.items.count(), 1)

    def test_successful_payment_before_expiry_is_not_released(self):
        order, reservation = self.create_online_order("paid")
        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference="capture-before-expiry",
            payment_attempt_id=PaymentAttempt.objects.get(order=order).pk,
        )
        self.assertEqual(result.disposition, "committed")

        self.run_command(at=reservation.expires_at + timedelta(minutes=1))

        reservation.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(reservation.status, InventoryReservation.Status.COMMITTED)
        self.assertEqual(self.product.stock_quantity, 99)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertFalse(InventoryMovement.objects.filter(
            reservation=reservation,
            movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
        ).exists())

    def test_late_capture_after_expiry_is_not_committed_or_refunded_twice_by_command(self):
        order, reservation = self.create_online_order("late-capture")
        expired_at = self.expire_reservation_at(
            reservation,
            timezone.now() - timedelta(seconds=1),
        )
        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference="capture-after-expiry",
            payment_attempt_id=PaymentAttempt.objects.get(order=order).pk,
        )
        self.assertEqual(result.disposition, "refund_required")

        self.run_command(at=expired_at + timedelta(seconds=1))

        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 100)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).count(), 0)
        self.assertEqual(Refund.objects.filter(order=order).count(), 1)
        self.assertEqual(PaymentEvent.objects.filter(order=order).count(), 1)

    def test_repeated_command_execution_does_not_release_twice(self):
        order, reservation = self.create_online_order("repeat")
        self.expire_reservation_at(reservation, timezone.now() - timedelta(seconds=1))

        first_output, _ = self.run_command()
        second_output, _ = self.run_command()

        self.assertIn("released_reservations=1", first_output)
        self.assertIn("released_reservations=0", second_output)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
        ).count(), 1)

    def test_authorized_payment_state_is_reported_for_reconciliation_without_release(self):
        order, reservation = self.create_online_order("authorized")
        self.expire_reservation_at(reservation, timezone.now() - timedelta(seconds=1))
        Order._base_manager.filter(pk=order.pk).update(
            payment_status=Order.PaymentStatus.AUTHORIZED,
        )
        output = StringIO()
        errors = StringIO()

        with self.assertRaises(CommandError):
            call_command("expire_online_reservations", stdout=output, stderr=errors)

        reservation.refresh_from_db()
        self.product.refresh_from_db()
        self.assertIn("reconciliation_required_orders=1", output.getvalue())
        self.assertIn(f"Order {order.pk}", errors.getvalue())
        self.assertEqual(reservation.status, InventoryReservation.Status.ACTIVE)
        self.assertEqual(self.product.reserved_quantity, 1)

    def test_one_order_failure_does_not_prevent_later_orders_from_expiring(self):
        first, first_reservation = self.create_online_order("failure-first")
        second, second_reservation = self.create_online_order("failure-second")
        self.expire_reservation_at(first_reservation, timezone.now() - timedelta(seconds=1))
        self.expire_reservation_at(second_reservation, timezone.now() - timedelta(seconds=1))

        from inventory.management.commands import expire_online_reservations as command_module

        actual_expiry = command_module.expire_online_reservations

        def fail_first_order(*, order_ids, **kwargs):
            if first.pk in order_ids:
                raise RuntimeError("database details must not be printed")
            return actual_expiry(order_ids=order_ids, **kwargs)

        output = StringIO()
        errors = StringIO()
        with patch.object(
            command_module,
            "expire_online_reservations",
            side_effect=fail_first_order,
        ), self.assertRaises(CommandError):
            call_command("expire_online_reservations", stdout=output, stderr=errors)

        first_reservation.refresh_from_db()
        second_reservation.refresh_from_db()
        self.assertEqual(first_reservation.status, InventoryReservation.Status.ACTIVE)
        self.assertEqual(second_reservation.status, InventoryReservation.Status.EXPIRED)
        self.assertIn("failed_orders=1", output.getvalue())
        self.assertIn("processed_orders=1", output.getvalue())
        self.assertNotIn("database details", errors.getvalue())

    def test_failure_rolls_back_reservation_stock_and_ledger_changes(self):
        order, reservation = self.create_online_order("rollback")
        self.expire_reservation_at(reservation, timezone.now() - timedelta(seconds=1))
        movements_before = list(
            InventoryMovement.objects.filter(reservation=reservation)
            .order_by("pk")
            .values()
        )
        self.assertEqual(len(movements_before), 1)
        self.assertEqual(
            movements_before[0]["movement_type"],
            InventoryMovement.Type.RESERVATION_HOLD,
        )
        output = StringIO()
        errors = StringIO()

        with patch(
            "inventory.services._movement",
            side_effect=RuntimeError("internal database details"),
        ) as movement_writer, self.assertRaises(CommandError):
            call_command("expire_online_reservations", stdout=output, stderr=errors)

        order.refresh_from_db()
        reservation.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(reservation.status, InventoryReservation.Status.ACTIVE)
        self.assertEqual(self.product.stock_quantity, 100)
        self.assertEqual(self.product.reserved_quantity, 1)
        movements_after = list(
            InventoryMovement.objects.filter(reservation=reservation)
            .order_by("pk")
            .values()
        )
        movement_writer.assert_called_once()
        self.assertEqual(
            movement_writer.call_args.kwargs["movement_type"],
            InventoryMovement.Type.RESERVATION_RELEASE,
        )
        self.assertEqual(movements_after, movements_before)
        self.assertNotIn("internal database details", errors.getvalue())


class ReservationExpiryPostgreSQLConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    @skipUnlessDBFeature("has_select_for_update")
    def test_two_expiry_workers_release_an_order_reservation_once(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={"shipping_amount_inclusive": Decimal("50.00")},
        )
        category = Category.objects.create(name="Concurrent Expiry Category")
        product = Product.objects.create(
            name="Concurrent Expiry Product",
            price=Decimal("100.00"),
            category=category,
            stock_quantity=2,
            maximum_quantity_per_customer=2,
            is_published=True,
        )
        customer = User.objects.create_user(
            username="concurrent-expiry-customer",
            email="concurrent-expiry-customer@example.com",
            password="CustomerPassword123!",
            role="customer",
        )
        address = Address.objects.create(
            user=customer,
            full_name="Concurrent Expiry Buyer",
            phone_number="9876543210",
            address_line_1="20 Expiry Road",
            city="Kochi",
            state="Kerala",
            postal_code="682001",
            country="India",
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        order = create_order_from_cart(
            customer=customer,
            delivery_address=address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )
        reservation = order.items.get().inventory_reservation
        expired_at = timezone.now() - timedelta(seconds=1)
        InventoryReservation._base_manager.filter(pk=reservation.pk).update(
            created_at=expired_at - timedelta(minutes=15),
            expires_at=expired_at,
        )
        fixed_now = timezone.now()
        barrier = Barrier(2)

        def run_worker():
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                return expire_online_reservations_for_order(order.pk, fixed_now)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            released_counts = list(executor.map(lambda _: run_worker(), range(2)))

        reservation.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(sum(released_counts), 1)
        self.assertEqual(reservation.status, InventoryReservation.Status.EXPIRED)
        self.assertEqual(product.reserved_quantity, 0)
        self.assertEqual(InventoryMovement.objects.filter(
            reservation=reservation,
            movement_type=InventoryMovement.Type.RESERVATION_RELEASE,
        ).count(), 1)


def expire_online_reservations_for_order(order_id, now):
    """Small worker wrapper shared by the PostgreSQL concurrency test."""
    from inventory.services import expire_online_reservations

    return expire_online_reservations(now=now, order_ids=[order_id])

