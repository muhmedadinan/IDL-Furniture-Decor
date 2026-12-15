from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Address, User

from .models import (
    Cart,
    CartItem,
    Category,
    CommerceConfiguration,
    InventoryMovement,
    InventoryReservation,
    Order,
    Product,
    PaymentAttempt,
    PaymentEvent,
    Refund,
)
from .services import (
    create_payment_attempt,
    create_order_from_cart,
    expire_online_reservations,
    move_inventory_to_restricted_bucket,
    record_verified_online_payment,
    record_verified_refund_completion,
    release_restricted_inventory,
)
from . import services as inventory_services


class OrderInventoryServiceTests(TestCase):
    def setUp(self):
        self.customer = self.make_customer('inventory-customer')
        self.address = self.make_address(self.customer)
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.category = Category.objects.create(name='Inventory Service Category')
        self.product = Product.objects.create(
            name='Inventory Service Chair',
            price=Decimal('1250.00'),
            category=self.category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        self.cart = Cart.objects.create(customer=self.customer)

    @staticmethod
    def make_customer(suffix):
        return User.objects.create_user(
            username=suffix,
            email=f'{suffix}@example.com',
            password='CustomerPassword123!',
            role='customer',
        )

    @staticmethod
    def make_address(customer):
        return Address.objects.create(
            user=customer,
            full_name='Inventory Recipient',
            phone_number='9876543210',
            address_line_1='4 Stock Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )

    def add_to_cart(self, product=None, quantity=1):
        return CartItem.objects.create(
            cart=self.cart,
            product=product or self.product,
            quantity=quantity,
        )

    def create_from_cart(self, method, shipping=Decimal('0.00')):
        return create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=method,
            shipping_amount_inclusive=shipping,
        )

    def test_cod_order_uses_authoritative_price_and_deducts_stock_once(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.COD)

        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(order.items_subtotal_inclusive, Decimal('2500.00'))
        self.assertEqual(order.items.get().unit_price_inclusive, Decimal('1250.00'))
        self.assertEqual(self.product.stock_quantity, 3)
        self.assertEqual(self.product.available_stock, 3)
        self.assertFalse(self.cart.items.exists())
        self.assertEqual(
            InventoryMovement.objects.filter(
                order_item=order.items.get(),
                movement_type=InventoryMovement.Type.SALE_COMMIT,
            ).count(),
            1,
        )

    def test_online_order_reserves_stock_for_fifteen_minutes_without_committing(self):
        stale_product = self.product
        self.add_to_cart(quantity=3)
        before = timezone.now()
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        reservation = order.items.get().inventory_reservation
        self.product.refresh_from_db()

        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(reservation.status, InventoryReservation.Status.ACTIVE)
        self.assertLessEqual(reservation.expires_at, before + timedelta(minutes=15, seconds=2))
        self.assertGreaterEqual(reservation.expires_at, before + timedelta(minutes=15))
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 3)
        self.assertEqual(self.product.available_stock, 2)
        self.assertFalse(self.cart.items.exists())

        stale_product.name = 'Renamed Inventory Service Chair'
        stale_product.save(update_fields={'name'})
        self.product.refresh_from_db()
        self.assertEqual(self.product.reserved_quantity, 3)

    def test_second_customer_cannot_reserve_units_already_held(self):
        self.product.stock_quantity = 2
        self.product.save(update_fields={'stock_quantity'})
        self.add_to_cart(quantity=2)
        self.create_from_cart(Order.PaymentMethod.RAZORPAY)

        other = self.make_customer('inventory-customer-two')
        other_address = self.make_address(other)
        other_cart = Cart.objects.create(customer=other)
        CartItem.objects.create(cart=other_cart, product=self.product, quantity=1)
        with self.assertRaises(ValidationError):
            create_order_from_cart(
                customer=other,
                delivery_address=other_address,
                payment_method=Order.PaymentMethod.COD,
            )
        self.product.refresh_from_db()
        self.assertEqual(self.product.reserved_quantity, 2)
        self.assertEqual(self.product.stock_quantity, 2)
        self.assertEqual(Order.objects.count(), 1)
        self.assertTrue(other_cart.items.exists())

    def test_reservation_expiry_releases_stock_and_late_payment_requires_refund(self):
        self.add_to_cart(quantity=2)
        fixed_now = timezone.now()
        with patch('catalog.services.timezone.now', return_value=fixed_now):
            order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)

        expired_at = fixed_now + timedelta(minutes=16)
        self.assertEqual(expire_online_reservations(now=expired_at), 1)
        self.assertEqual(expire_online_reservations(now=expired_at), 0)
        order.refresh_from_db()
        reservation = order.items.get().inventory_reservation
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.EXPIRED)
        self.assertEqual(reservation.status, InventoryReservation.Status.EXPIRED)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertEqual(self.product.stock_quantity, 5)

        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-late-001',
            verified_at=expired_at,
            idempotency_key=uuid4(),
        )
        self.assertEqual(result.disposition, 'refund_required')
        self.assertEqual(result.order.status, Order.Status.EXPIRED)
        self.assertEqual(result.order.payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(PaymentAttempt.objects.filter(order=order).count(), 1)
        capture = PaymentEvent.objects.get(order=order, provider_capture_id='capture-late-001')
        self.assertEqual(capture.processing_status, PaymentEvent.ProcessingStatus.REFUND_PENDING)
        self.assertEqual(capture.refunds.count(), 1)
        self.assertEqual(capture.refunds.get().status, Refund.Status.REQUESTED)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).exists())
        duplicate = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-late-001',
            verified_at=expired_at,
        )
        self.assertEqual(duplicate.disposition, 'refund_required')
        self.assertEqual(PaymentEvent.objects.filter(order=order).count(), 1)
        self.assertEqual(Refund.objects.filter(order=order).count(), 1)

    def test_verified_online_payment_commits_only_the_active_reservation_once(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        key = uuid4()
        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-live-001',
            idempotency_key=key,
        )
        self.product.refresh_from_db()
        result.order.refresh_from_db()
        self.assertEqual(result.disposition, 'committed')
        self.assertEqual(result.order.status, Order.Status.CONFIRMED)
        self.assertEqual(result.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.product.stock_quantity, 3)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertEqual(
            InventoryMovement.objects.filter(
                order_item=order.items.get(),
                movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
            ).count(),
            1,
        )
        duplicate = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-live-001',
            idempotency_key=key,
        )
        self.assertEqual(duplicate.disposition, 'committed')
        self.assertEqual(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).count(), 1)

    def test_two_distinct_captures_are_preserved_and_extra_capture_is_refundable(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        first = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-distinct-001',
            provider_event_id='event-distinct-001',
        )
        second = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-distinct-002',
            provider_event_id='event-distinct-002',
        )

        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(first.disposition, 'committed')
        self.assertEqual(second.disposition, 'refund_required')
        self.assertEqual(PaymentEvent.objects.filter(order=order).count(), 2)
        self.assertEqual(
            set(PaymentEvent.objects.filter(order=order).values_list('provider_capture_id', flat=True)),
            {'capture-distinct-001', 'capture-distinct-002'},
        )
        self.assertEqual(Refund.objects.filter(order=order).count(), 1)
        self.assertEqual(Refund.objects.get(order=order).payment_event.provider_capture_id, 'capture-distinct-002')
        self.assertEqual(order.payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(self.product.stock_quantity, 3)
        self.assertEqual(self.product.reserved_quantity, 0)

    def test_capture_after_customer_cancellation_is_recorded_and_refund_requested(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        cancelled = order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Customer changed their mind.',
            idempotency_key=uuid4(),
        )
        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-after-cancel-001',
        )

        cancelled.refresh_from_db()
        self.product.refresh_from_db()
        capture = PaymentEvent.objects.get(provider_capture_id='capture-after-cancel-001')
        refund = Refund.objects.get(payment_event=capture)
        self.assertEqual(result.disposition, 'refund_required')
        self.assertEqual(cancelled.status, Order.Status.CANCELLED)
        self.assertEqual(cancelled.payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(refund.reason_code, Refund.ReasonCode.LATE_CAPTURE)
        self.assertEqual(refund.status, Refund.Status.REQUESTED)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).exists())

    def test_cancelling_paid_online_order_restores_stock_and_requests_refund_once(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-cancel-paid-001',
        )
        idempotency_key = uuid4()
        cancelled = order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Customer requested cancellation.',
            idempotency_key=idempotency_key,
        )
        replay = order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Customer requested cancellation.',
            idempotency_key=idempotency_key,
        )

        cancelled.refresh_from_db()
        self.product.refresh_from_db()
        capture = PaymentEvent.objects.get(provider_capture_id='capture-cancel-paid-001')
        self.assertEqual(replay.pk, cancelled.pk)
        self.assertEqual(cancelled.payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(capture.processing_status, PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED)
        self.assertEqual(capture.refunds.count(), 1)
        self.assertEqual(capture.refunds.get().status, Refund.Status.REQUESTED)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)

    def test_admin_cancellation_of_paid_online_order_requests_refund(self):
        self.add_to_cart(quantity=1)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-admin-cancel-001',
        )
        admin = User.objects.create_user(
            username='inventory-refund-admin',
            email='inventory-refund-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )

        cancelled = order.transition_to(
            Order.Status.CANCELLED,
            actor=admin,
            reason='Admin cancelled before dispatch.',
            idempotency_key=uuid4(),
        )
        capture = PaymentEvent.objects.get(provider_capture_id='capture-admin-cancel-001')
        refund = Refund.objects.get(payment_event=capture)

        self.assertEqual(cancelled.status, Order.Status.CANCELLED)
        self.assertEqual(cancelled.payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(refund.requested_by_id, admin.pk)
        self.assertEqual(refund.status, Refund.Status.REQUESTED)

    def test_refund_completion_requires_controlled_verified_operation_and_is_idempotent(self):
        self.add_to_cart(quantity=1)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Cancel before shipment.',
            idempotency_key=uuid4(),
        )
        record_verified_online_payment(
            order_id=order.pk,
            provider_reference='capture-refund-completion-001',
        )
        capture = PaymentEvent.objects.get(provider_capture_id='capture-refund-completion-001')
        refund = Refund.objects.get(payment_event=capture)

        with self.assertRaises(ValidationError):
            Refund.objects.filter(pk=refund.pk).update(
                status=Refund.Status.SUCCEEDED,
                completed_at=timezone.now(),
                provider_refund_id='refund-unverified',
            )
        refund.status = Refund.Status.PROCESSING
        with self.assertRaises(ValidationError):
            refund.save()
        with self.assertRaises(ValidationError):
            record_verified_refund_completion(
                refund_id=refund.pk,
                order_id=order.pk + 1000,
                payment_event_id=capture.pk,
                provider_refund_id='refund-verified-001',
            )

        completed = record_verified_refund_completion(
            refund_id=refund.pk,
            order_id=order.pk,
            payment_event_id=capture.pk,
            provider_refund_id='refund-verified-001',
        )
        replay = record_verified_refund_completion(
            refund_id=refund.pk,
            order_id=order.pk,
            payment_event_id=capture.pk,
            provider_refund_id='refund-verified-001',
        )
        self.assertEqual(completed.status, Refund.Status.SUCCEEDED)
        self.assertEqual(replay.pk, completed.pk)
        self.assertEqual(Refund.objects.filter(payment_event=capture).count(), 1)
        completed.status = Refund.Status.FAILED
        with self.assertRaises(ValidationError):
            completed.save()

    def test_refund_completion_rejects_reused_provider_refund_identifier(self):
        self.add_to_cart(quantity=1)
        first_order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        first_order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='First order cancelled.',
            idempotency_key=uuid4(),
        )
        record_verified_online_payment(
            order_id=first_order.pk,
            provider_reference='capture-refund-id-collision-001',
        )
        first_refund = Refund.objects.get(order=first_order)
        record_verified_refund_completion(
            refund_id=first_refund.pk,
            order_id=first_order.pk,
            payment_event_id=first_refund.payment_event_id,
            provider_refund_id='provider-refund-collision-001',
        )

        second = self.make_customer('refund-collision-customer')
        second_address = self.make_address(second)
        second_cart = Cart.objects.create(customer=second)
        CartItem.objects.create(cart=second_cart, product=self.product, quantity=1)
        second_order = create_order_from_cart(
            customer=second,
            delivery_address=second_address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )
        second_order.transition_to(
            Order.Status.CANCELLED,
            actor=second,
            reason='Second order cancelled.',
            idempotency_key=uuid4(),
        )
        record_verified_online_payment(
            order_id=second_order.pk,
            provider_reference='capture-refund-id-collision-002',
        )
        second_refund = Refund.objects.get(order=second_order)

        with self.assertRaises(ValidationError):
            record_verified_refund_completion(
                refund_id=second_refund.pk,
                order_id=second_order.pk,
                payment_event_id=second_refund.payment_event_id,
                provider_refund_id='provider-refund-collision-001',
            )
        second_refund.refresh_from_db()
        self.assertEqual(second_refund.status, Refund.Status.REQUESTED)

    def test_payment_retry_attempts_use_order_amount_and_idempotency(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        key = uuid4()
        retry = create_payment_attempt(order_id=order.pk, idempotency_key=key)
        replay = create_payment_attempt(order_id=order.pk, idempotency_key=key)
        next_retry = create_payment_attempt(order_id=order.pk, idempotency_key=uuid4())

        self.assertEqual(retry.attempt_number, 2)
        self.assertEqual(replay.pk, retry.pk)
        self.assertEqual(next_retry.attempt_number, 3)
        self.assertEqual(retry.amount, order.payable_total_inclusive)
        self.assertEqual(retry.currency, 'INR')
        self.assertEqual(PaymentAttempt.objects.filter(order=order).count(), 3)

        expire_online_reservations(now=timezone.now() + timedelta(minutes=16))
        with self.assertRaises(ValidationError):
            create_payment_attempt(order_id=order.pk, idempotency_key=uuid4())

    def test_provider_capture_identifier_cannot_be_reused_for_another_order(self):
        self.add_to_cart(quantity=1)
        first_order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        record_verified_online_payment(
            order_id=first_order.pk,
            provider_reference='capture-cross-order-001',
            provider_event_id='event-cross-order-001',
        )
        second = self.make_customer('capture-collision-customer')
        second_address = self.make_address(second)
        second_cart = Cart.objects.create(customer=second)
        CartItem.objects.create(cart=second_cart, product=self.product, quantity=1)
        second_order = create_order_from_cart(
            customer=second,
            delivery_address=second_address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )

        with self.assertRaises(ValidationError):
            record_verified_online_payment(
                order_id=second_order.pk,
                provider_reference='capture-cross-order-001',
                provider_event_id='event-cross-order-001',
            )
        self.assertEqual(PaymentEvent.objects.filter(provider_capture_id='capture-cross-order-001').count(), 1)
        self.assertEqual(second_order.payment_events.count(), 0)
        self.assertEqual(second_order.payment_status, Order.PaymentStatus.PENDING)

    def test_provider_event_identifier_cannot_be_reused_for_another_order(self):
        self.add_to_cart(quantity=1)
        first_order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        record_verified_online_payment(
            order_id=first_order.pk,
            provider_reference='capture-event-collision-001',
            provider_event_id='provider-event-cross-order-001',
        )
        second = self.make_customer('event-collision-customer')
        second_address = self.make_address(second)
        second_cart = Cart.objects.create(customer=second)
        CartItem.objects.create(cart=second_cart, product=self.product, quantity=1)
        second_order = create_order_from_cart(
            customer=second,
            delivery_address=second_address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )

        with self.assertRaises(ValidationError):
            record_verified_online_payment(
                order_id=second_order.pk,
                provider_reference='capture-event-collision-002',
                provider_event_id='provider-event-cross-order-001',
            )
        self.assertEqual(PaymentEvent.objects.filter(
            provider_event_id='provider-event-cross-order-001',
        ).count(), 1)
        self.assertFalse(second_order.payment_events.exists())
        self.assertEqual(second_order.payment_status, Order.PaymentStatus.PENDING)

    def test_legacy_reconciliation_capture_replay_is_non_actionable(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        reservation = order.items.get().inventory_reservation
        legacy_event_id = f'legacy-order-{order.pk}'
        capture = PaymentEvent.objects.create(
            order=order,
            attempt=order.payment_attempts.get(),
            provider='razorpay',
            provider_event_id=legacy_event_id,
            provider_capture_id='legacy-reconciliation-capture',
            amount=order.payable_total_inclusive,
            currency=order.currency,
            captured_at=timezone.now(),
            processing_status=PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED,
            reconciliation_note='Manual review required for the historical refund amount.',
        )

        first = record_verified_online_payment(
            order_id=order.pk,
            provider_reference=capture.provider_capture_id,
            provider_event_id=legacy_event_id,
        )
        with patch(
            'catalog.services._record_verified_online_payment_transaction',
            side_effect=IntegrityError('Simulated provider identifier race.'),
        ):
            retry = record_verified_online_payment(
                order_id=order.pk,
                provider_reference=capture.provider_capture_id,
                provider_event_id=legacy_event_id,
            )

        self.assertEqual(first.disposition, 'reconciliation_required')
        self.assertEqual(retry.disposition, 'reconciliation_required')
        self.assertEqual(PaymentEvent.objects.filter(pk=capture.pk).count(), 1)
        self.assertFalse(Refund.objects.filter(payment_event=capture).exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 2)
        self.assertEqual(reservation.status, InventoryReservation.Status.ACTIVE)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).exists())

        with self.assertRaises(ValidationError):
            inventory_services._refund_for_capture_locked(
                capture=capture,
                amount=capture.amount,
                reason_code=Refund.ReasonCode.LATE_CAPTURE,
                reason='Must remain manual reconciliation.',
                idempotency_key=uuid4(),
                requested_by=None,
                using='default',
            )

        order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Cancel the pending order.',
            idempotency_key=uuid4(),
        )
        self.assertFalse(Refund.objects.filter(payment_event=capture).exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 0)

    def test_refund_pending_capture_without_request_is_not_reported_actionable(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        capture = PaymentEvent.objects.create(
            order=order,
            attempt=order.payment_attempts.get(),
            provider='razorpay',
            provider_event_id='event-without-refund-request',
            provider_capture_id='capture-without-refund-request',
            amount=order.payable_total_inclusive,
            currency=order.currency,
            captured_at=timezone.now(),
            processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
        )

        first = record_verified_online_payment(
            order_id=order.pk,
            provider_reference=capture.provider_capture_id,
            provider_event_id=capture.provider_event_id,
        )
        with patch(
            'catalog.services._record_verified_online_payment_transaction',
            side_effect=IntegrityError('Simulated provider identifier race.'),
        ):
            replay = record_verified_online_payment(
                order_id=order.pk,
                provider_reference=capture.provider_capture_id,
                provider_event_id=capture.provider_event_id,
            )

        self.assertEqual(first.disposition, 'reconciliation_required')
        self.assertEqual(replay.disposition, 'reconciliation_required')
        self.assertFalse(Refund.objects.filter(payment_event=capture).exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 2)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).exists())

    def test_payment_record_and_stock_commit_roll_back_together(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        with patch('catalog.services._movement', side_effect=ValidationError('Injected ledger failure.')):
            with self.assertRaises(ValidationError):
                record_verified_online_payment(
                    order_id=order.pk,
                    provider_reference='capture-rollback-001',
                )

        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertFalse(PaymentEvent.objects.filter(order=order).exists())
        self.assertFalse(Refund.objects.filter(order=order).exists())
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 2)
        self.assertEqual(order.items.get().inventory_reservation.status, InventoryReservation.Status.ACTIVE)

    def test_capture_record_failure_rolls_back_inventory_commit(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        with patch.object(PaymentEvent, 'save', side_effect=ValidationError('Injected payment record failure.')):
            with self.assertRaises(ValidationError):
                record_verified_online_payment(
                    order_id=order.pk,
                    provider_reference='capture-record-failure-001',
                )

        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertFalse(PaymentEvent.objects.filter(order=order).exists())
        self.assertFalse(Refund.objects.filter(order=order).exists())
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 2)
        self.assertEqual(order.items.get().inventory_reservation.status, InventoryReservation.Status.ACTIVE)

    def test_unavailable_and_invalid_quantities_leave_cart_and_stock_unchanged(self):
        self.add_to_cart(quantity=1)
        self.product.is_published = False
        self.product.save(update_fields={'is_published'})
        with self.assertRaises(ValidationError):
            self.create_from_cart(Order.PaymentMethod.COD)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertTrue(self.cart.items.exists())
        self.assertEqual(Order.objects.count(), 0)

    def test_inactive_category_is_rejected_without_order_creation(self):
        self.add_to_cart()
        self.category.is_active = False
        self.category.save(update_fields={'is_active'})
        with self.assertRaises(ValidationError):
            self.create_from_cart(Order.PaymentMethod.COD)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(self.product.stock_quantity, 5)

    def test_deleted_product_is_rejected_without_order_creation(self):
        self.add_to_cart()
        self.product.delete()
        with self.assertRaises(ValidationError):
            self.create_from_cart(Order.PaymentMethod.COD)
        self.assertEqual(Order.objects.count(), 0)

    def test_out_of_stock_product_is_rejected(self):
        self.product.stock_quantity = 0
        self.product.save(update_fields={'stock_quantity'})
        self.add_to_cart()
        with self.assertRaises(ValidationError):
            self.create_from_cart(Order.PaymentMethod.COD)
        self.assertEqual(Order.objects.count(), 0)

    def test_inventory_failure_rolls_back_order_stock_movements_and_cart_clear(self):
        from unittest.mock import patch

        self.add_to_cart(quantity=2)
        with patch.object(
            InventoryMovement,
            'save',
            side_effect=ValidationError('forced movement failure'),
        ):
            with self.assertRaises(ValidationError):
                self.create_from_cart(Order.PaymentMethod.COD)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(Order.objects.count(), 0)
        self.assertTrue(self.cart.items.exists())

    def test_restricted_inventory_is_excluded_from_available_stock_and_can_be_released(self):
        move_inventory_to_restricted_bucket(
            product_id=self.product.pk,
            quantity=2,
            bucket='quarantined_quantity',
            reason='Inspection hold',
            idempotency_key=uuid4(),
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 3)
        move_inventory_to_restricted_bucket(
            product_id=self.product.pk,
            quantity=1,
            bucket='non_saleable_quantity',
            reason='Damaged packaging',
            idempotency_key=uuid4(),
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 2)
        release_restricted_inventory(
            product_id=self.product.pk,
            quantity=1,
            bucket='quarantined_quantity',
            reason='Inspection passed',
            idempotency_key=uuid4(),
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 3)

    def test_database_rejects_restricted_buckets_above_physical_stock(self):
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product._base_manager.filter(pk=self.product.pk).update(
                    quarantined_quantity=6,
                )

    def test_database_accepts_opening_balance_and_rejects_invalid_movement_shape(self):
        from django.db import IntegrityError, transaction

        opening = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.STOCK_RECEIPT,
            quantity=5,
            physical_delta=5,
            reason_code='inventory_opening_balance',
        )
        InventoryMovement._base_manager.bulk_create([opening])
        self.assertTrue(InventoryMovement.objects.filter(
            movement_type=InventoryMovement.Type.STOCK_RECEIPT,
            reason_code='inventory_opening_balance',
            product=self.product,
        ).exists())

        valid_reduction = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.STOCK_ADJUSTMENT,
            quantity=1,
            physical_delta=-1,
            reason_code='admin_stock_adjustment',
        )
        InventoryMovement._base_manager.bulk_create([valid_reduction])

        invalid_positive_adjustment = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.STOCK_ADJUSTMENT,
            quantity=1,
            physical_delta=1,
            reason_code='positive_adjustment',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([invalid_positive_adjustment])

        unsupported_disposition = InventoryMovement(
            product=self.product,
            movement_type='disposition',
            quantity=1,
            physical_delta=-1,
            reason_code='unsupported_disposition',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([unsupported_disposition])

        invalid = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
            quantity=2,
            physical_delta=2,
            reason_code='invalid_sale',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([invalid])

        missing_reservation_link = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.RESERVATION_HOLD,
            quantity=1,
            reserved_delta=1,
            reason_code='invalid_reservation',
            order_item_id=None,
            reservation_id=None,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([missing_reservation_link])

    def test_admin_stock_adjustments_record_actor_and_reject_reserved_stock_consumption(self):
        admin = User.objects.create_user(
            username='inventory-admin',
            email='inventory-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        client = APIClient()
        client.force_authenticate(admin)
        url = f'/api/admin/products/{self.product.pk}/'

        increased = client.patch(url, {'stock_quantity': 7}, format='json')
        self.assertEqual(increased.status_code, 200, increased.data)
        receipt = InventoryMovement.objects.get(
            product=self.product,
            reason_code='admin_stock_adjustment',
            physical_delta=2,
        )
        self.assertEqual(receipt.actor_id, admin.pk)
        self.assertEqual(receipt.movement_type, InventoryMovement.Type.STOCK_RECEIPT)

        reduced = client.patch(url, {'stock_quantity': 6}, format='json')
        self.assertEqual(reduced.status_code, 200, reduced.data)
        adjustment = InventoryMovement.objects.get(
            product=self.product,
            reason_code='admin_stock_adjustment',
            physical_delta=-1,
        )
        self.assertEqual(adjustment.actor_id, admin.pk)
        self.assertEqual(adjustment.movement_type, InventoryMovement.Type.STOCK_ADJUSTMENT)

        self.add_to_cart(quantity=3)
        self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        self.product.refresh_from_db()
        before_count = InventoryMovement.objects.filter(product=self.product).count()
        rejected = client.patch(url, {'stock_quantity': 2}, format='json')
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('stock_quantity', rejected.data['errors'])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 6)
        self.assertEqual(self.product.reserved_quantity, 3)
        self.assertEqual(InventoryMovement.objects.filter(product=self.product).count(), before_count)

    def test_failed_admin_stock_adjustment_rolls_back_product_and_ledger(self):
        admin = User.objects.create_user(
            username='inventory-admin-rollback',
            email='inventory-admin-rollback@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        client = APIClient()
        client.force_authenticate(admin)
        before_count = InventoryMovement.objects.filter(product=self.product).count()
        with patch.object(
            InventoryMovement,
            'save',
            side_effect=ValidationError('forced ledger failure'),
        ):
            response = client.patch(
                f'/api/admin/products/{self.product.pk}/',
                {'stock_quantity': 9},
                format='json',
            )
        self.assertEqual(response.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(InventoryMovement.objects.filter(product=self.product).count(), before_count)

    def test_cod_multi_product_failure_rolls_back_every_item_and_ledger_entry(self):
        second_product = Product.objects.create(
            name='Inventory Service Desk',
            price=Decimal('750.00'),
            category=self.category,
            stock_quantity=4,
            is_published=True,
        )
        self.add_to_cart(self.product, quantity=1)
        self.add_to_cart(second_product, quantity=2)
        original_movement = inventory_services._movement
        seen_product_ids = []

        def fail_after_first(*, product, **kwargs):
            seen_product_ids.append(product.pk)
            if len(seen_product_ids) == 2:
                raise ValidationError('forced second product movement failure')
            return original_movement(product=product, **kwargs)

        with patch('catalog.services._movement', side_effect=fail_after_first):
            with self.assertRaises(ValidationError):
                self.create_from_cart(Order.PaymentMethod.COD)

        self.assertEqual(seen_product_ids, sorted(seen_product_ids))
        self.product.refresh_from_db()
        second_product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(second_product.stock_quantity, 4)
        self.assertEqual(Order.objects.count(), 0)
        self.assertTrue(self.cart.items.exists())
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order__payment_method=Order.PaymentMethod.COD,
        ).exists())

    def test_configured_per_order_quantity_limit_is_enforced(self):
        self.add_to_cart(quantity=6)
        with self.assertRaises(ValidationError):
            self.create_from_cart(Order.PaymentMethod.COD)
        self.assertEqual(Order.objects.count(), 0)
        self.assertTrue(self.cart.items.exists())

    def test_cod_limit_includes_gst_inclusive_shipping(self):
        self.product.price = Decimal('9900.00')
        self.product.save(update_fields={'price'})
        self.add_to_cart()
        allowed = self.create_from_cart(Order.PaymentMethod.COD, Decimal('100.00'))
        self.assertEqual(allowed.payable_total_inclusive, Decimal('10000.00'))

        self.product.price = Decimal('10000.00')
        self.product.save(update_fields={'price'})
        second_cart = Cart.objects.create(customer=self.make_customer('inventory-cod-over-limit'))
        other = second_cart.customer
        other_address = self.make_address(other)
        CartItem.objects.create(cart=second_cart, product=self.product, quantity=1)
        with self.assertRaises(ValidationError):
            create_order_from_cart(
                customer=other,
                delivery_address=other_address,
                payment_method=Order.PaymentMethod.COD,
                shipping_amount_inclusive=Decimal('0.01'),
            )
        self.assertEqual(Order.objects.count(), 1)
        self.assertTrue(second_cart.items.exists())

    def test_cancelled_committed_stock_is_restored_once(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.COD)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 3)
        key = uuid4()
        cancelled = order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Please cancel before dispatch.',
            idempotency_key=key,
        )
        self.product.refresh_from_db()
        self.assertEqual(cancelled.status, Order.Status.CANCELLED)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)
        order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Please cancel before dispatch.',
            idempotency_key=key,
        )
        with self.assertRaises(ValidationError):
            order.transition_to(
                Order.Status.CANCELLED,
                actor=self.customer,
                reason='Retry with a different request key.',
                idempotency_key=uuid4(),
            )
        self.assertEqual(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)

    def test_cancelled_unpaid_online_order_releases_reservation_without_stock_restore(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Cancel my unpaid order.',
            idempotency_key=uuid4(),
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists())


class InventoryPostgreSQLConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )

    def make_online_order(self, suffix, product):
        customer = User.objects.create_user(
            username=f'payment-concurrency-{suffix}',
            email=f'payment-concurrency-{suffix}@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Payment Concurrency Buyer',
            phone_number='9876543210',
            address_line_1='11 Payment Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        order = create_order_from_cart(
            customer=customer,
            delivery_address=address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )
        return customer.pk, order.pk

    @skipUnlessDBFeature('has_select_for_update')
    def test_two_customers_cannot_buy_the_same_last_unit(self):
        category = Category.objects.create(name='Last Unit Concurrency Category')
        product = Product.objects.create(
            name='Last Unit Concurrency Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=1,
            maximum_quantity_per_customer=1,
            is_published=True,
        )
        customers = []
        for index in range(2):
            customer = User.objects.create_user(
                username=f'last-unit-{index}',
                email=f'last-unit-{index}@example.com',
                password='CustomerPassword123!',
                role='customer',
            )
            address = Address.objects.create(
                user=customer,
                full_name='Last Unit Buyer',
                phone_number='9876543210',
                address_line_1='1 Concurrency Road',
                city='Kochi',
                state='Kerala',
                postal_code='682001',
                country='India',
            )
            cart = Cart.objects.create(customer=customer)
            CartItem.objects.create(cart=cart, product=product, quantity=1)
            customers.append((customer.pk, address.pk))

        gate = Barrier(2)

        def attempt(customer_id, address_id):
            close_old_connections()
            try:
                customer = User.objects.get(pk=customer_id)
                address = Address.objects.get(pk=address_id)
                gate.wait(timeout=5)
                create_order_from_cart(
                    customer=customer,
                    delivery_address=address,
                    payment_method=Order.PaymentMethod.COD,
                )
                return 'created'
            except ValidationError:
                return 'rejected'
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda pair: attempt(*pair), customers))
        self.assertCountEqual(outcomes, ['created', 'rejected'])
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, 0)
        self.assertEqual(Order.objects.count(), 1)

    @skipUnlessDBFeature('has_select_for_update')
    def test_cod_purchase_racing_admin_stock_reduction_preserves_inventory(self):
        category = Category.objects.create(name='Admin Inventory Race Category')
        product = Product.objects.create(
            name='Admin Inventory Race Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=1,
            maximum_quantity_per_customer=1,
            is_published=True,
        )
        customer = User.objects.create_user(
            username='inventory-race-customer',
            email='inventory-race-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Race Buyer',
            phone_number='9876543210',
            address_line_1='3 Race Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        admin = User.objects.create_user(
            username='inventory-race-admin',
            email='inventory-race-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        gate = Barrier(2)

        def place_order():
            close_old_connections()
            try:
                locked_customer = User.objects.get(pk=customer.pk)
                locked_address = Address.objects.get(pk=address.pk)
                gate.wait(timeout=5)
                try:
                    create_order_from_cart(
                        customer=locked_customer,
                        delivery_address=locked_address,
                        payment_method=Order.PaymentMethod.COD,
                    )
                    return 'created'
                except ValidationError:
                    return 'rejected'
            finally:
                close_old_connections()

        def reduce_stock():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=admin.pk))
                gate.wait(timeout=5)
                response = client.patch(
                    f'/api/admin/products/{product.pk}/',
                    {'stock_quantity': 0},
                    format='json',
                )
                return response.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            order_result, adjustment_status = list(executor.map(
                lambda callback: callback(), (place_order, reduce_stock),
            ))

        self.assertIn(order_result, {'created', 'rejected'})
        self.assertEqual(adjustment_status, 200)
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, 0)
        self.assertGreaterEqual(product.available_stock, 0)
        self.assertEqual(
            sum(InventoryMovement.objects.filter(product=product).values_list(
                'physical_delta', flat=True,
            )),
            product.stock_quantity,
        )
        self.assertEqual(Order.objects.count(), int(order_result == 'created'))

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_payment_retry_attempts_receive_unique_numbers(self):
        category = Category.objects.create(name='Payment Retry Concurrency Category')
        product = Product.objects.create(
            name='Payment Retry Concurrency Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=3,
            maximum_quantity_per_customer=3,
            is_published=True,
        )
        _, order_id = self.make_online_order('retry', product)
        keys = [uuid4(), uuid4()]
        gate = Barrier(2)

        def retry(key):
            close_old_connections()
            try:
                gate.wait(timeout=5)
                return create_payment_attempt(order_id=order_id, idempotency_key=key).attempt_number
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            attempt_numbers = list(executor.map(retry, keys))
        self.assertCountEqual(attempt_numbers, [2, 3])
        self.assertEqual(PaymentAttempt.objects.filter(order_id=order_id).count(), 3)

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_distinct_captures_commit_once_and_queue_the_other_refund(self):
        category = Category.objects.create(name='Concurrent Captures Category')
        product = Product.objects.create(
            name='Concurrent Captures Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=2,
            maximum_quantity_per_customer=2,
            is_published=True,
        )
        _, order_id = self.make_online_order('captures', product)
        gate = Barrier(2)

        def capture(reference):
            close_old_connections()
            try:
                gate.wait(timeout=5)
                return record_verified_online_payment(
                    order_id=order_id,
                    provider_reference=reference,
                    provider_event_id=f'event-{reference}',
                ).disposition
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(capture, ('capture-race-a', 'capture-race-b')))
        self.assertCountEqual(results, ['committed', 'refund_required'])
        self.assertEqual(PaymentEvent.objects.filter(order_id=order_id).count(), 2)
        self.assertEqual(Refund.objects.filter(order_id=order_id).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order_id=order_id,
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).count(), 1)

    @skipUnlessDBFeature('has_select_for_update')
    def test_payment_verification_racing_cancellation_never_loses_capture_or_refund(self):
        category = Category.objects.create(name='Payment Cancellation Race Category')
        product = Product.objects.create(
            name='Payment Cancellation Race Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=2,
            maximum_quantity_per_customer=2,
            is_published=True,
        )
        customer_id, order_id = self.make_online_order('cancel-race', product)
        gate = Barrier(2)

        def cancel():
            close_old_connections()
            try:
                order = Order.objects.get(pk=order_id)
                customer = User.objects.get(pk=customer_id)
                gate.wait(timeout=5)
                return order.transition_to(
                    Order.Status.CANCELLED,
                    actor=customer,
                    reason='Concurrent cancellation request.',
                    idempotency_key=uuid4(),
                ).status
            finally:
                close_old_connections()

        def capture():
            close_old_connections()
            try:
                gate.wait(timeout=5)
                return record_verified_online_payment(
                    order_id=order_id,
                    provider_reference='capture-cancel-race',
                ).disposition
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            cancel_future = executor.submit(cancel)
            capture_future = executor.submit(capture)
            self.assertEqual(cancel_future.result(), Order.Status.CANCELLED)
            self.assertIn(capture_future.result(), {'committed', 'refund_required'})

        order = Order.objects.get(pk=order_id)
        product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(PaymentEvent.objects.filter(order=order).count(), 1)
        self.assertEqual(Refund.objects.filter(order=order).count(), 1)
        self.assertEqual(product.stock_quantity, 2)
        self.assertEqual(product.reserved_quantity, 0)

    @skipUnlessDBFeature('has_select_for_update')
    def test_expiry_racing_late_capture_releases_stock_and_records_refund_once(self):
        category = Category.objects.create(name='Payment Expiry Race Category')
        product = Product.objects.create(
            name='Payment Expiry Race Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=2,
            maximum_quantity_per_customer=2,
            is_published=True,
        )
        _, order_id = self.make_online_order('expiry-race', product)
        reservation = InventoryReservation.objects.get(order_item__order_id=order_id)
        InventoryReservation._base_manager.filter(pk=reservation.pk).update(
            expires_at=reservation.created_at + timedelta(microseconds=1),
        )
        gate = Barrier(2)

        def expire():
            close_old_connections()
            try:
                gate.wait(timeout=5)
                return expire_online_reservations()
            finally:
                close_old_connections()

        def capture():
            close_old_connections()
            try:
                gate.wait(timeout=5)
                return record_verified_online_payment(
                    order_id=order_id,
                    provider_reference='capture-expiry-race',
                ).disposition
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            expire_future = executor.submit(expire)
            capture_future = executor.submit(capture)
            expire_future.result()
            self.assertEqual(capture_future.result(), 'refund_required')

        order = Order.objects.get(pk=order_id)
        product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.EXPIRED)
        self.assertEqual(PaymentEvent.objects.filter(order=order).count(), 1)
        self.assertEqual(Refund.objects.filter(order=order).count(), 1)
        self.assertEqual(product.stock_quantity, 2)
        self.assertEqual(product.reserved_quantity, 0)

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_checkout_submissions_from_one_cart_create_one_order(self):
        category = Category.objects.create(name='Duplicate Checkout Category')
        product = Product.objects.create(
            name='Duplicate Checkout Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=2,
            maximum_quantity_per_customer=2,
            is_published=True,
        )
        customer = User.objects.create_user(
            username='duplicate-checkout-customer',
            email='duplicate-checkout-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Duplicate Checkout Buyer',
            phone_number='9876543210',
            address_line_1='15 Checkout Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        gate = Barrier(2)

        def checkout():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=customer.pk))
                gate.wait(timeout=5)
                response = client.post(
                    '/api/orders/',
                    {
                        'delivery_address_id': address.pk,
                        'payment_method': Order.PaymentMethod.COD,
                    },
                    format='json',
                )
                return response.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(lambda _: checkout(), range(2)))

        self.assertCountEqual(statuses, [201, 400])
        self.assertEqual(Order.objects.count(), 1)
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, 1)
        self.assertFalse(cart.items.exists())

    @skipUnlessDBFeature('has_select_for_update')
    def test_checkout_racing_shipping_update_snapshots_one_consistent_amount(self):
        category = Category.objects.create(name='Shipping Configuration Race Category')
        product = Product.objects.create(
            name='Shipping Configuration Race Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=2,
            maximum_quantity_per_customer=2,
            is_published=True,
        )
        customer = User.objects.create_user(
            username='shipping-race-customer',
            email='shipping-race-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Shipping Race Buyer',
            phone_number='9876543210',
            address_line_1='16 Shipping Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        admin = User.objects.create_user(
            username='shipping-race-admin',
            email='shipping-race-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        gate = Barrier(2)

        def checkout():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=customer.pk))
                gate.wait(timeout=5)
                return client.post(
                    '/api/orders/',
                    {
                        'delivery_address_id': address.pk,
                        'payment_method': Order.PaymentMethod.COD,
                    },
                    format='json',
                ).status_code
            finally:
                close_old_connections()

        def update_shipping():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=admin.pk))
                gate.wait(timeout=5)
                return client.patch(
                    '/api/admin/settings/shipping/',
                    {'shipping_amount_inclusive': '73.25'},
                    format='json',
                ).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            checkout_future = executor.submit(checkout)
            update_future = executor.submit(update_shipping)
            self.assertEqual(checkout_future.result(), 201)
            self.assertEqual(update_future.result(), 200)

        order = Order.objects.get()
        self.assertIn(
            order.shipping_amount_inclusive,
            (Decimal('50.00'), Decimal('73.25')),
        )
        self.assertEqual(
            order.payable_total_inclusive,
            order.items_subtotal_inclusive + order.shipping_amount_inclusive,
        )
        self.assertEqual(
            CommerceConfiguration.objects.get().shipping_amount_inclusive,
            Decimal('73.25'),
        )
