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
from cart.models import Cart, CartItem
from orders.models import CustomerRefundRequest, Order
from inventory.models import InventoryMovement, InventoryReservation

from catalog.models import (
    Category,
    CommerceConfiguration,
    Product,
)
from payments.models import (
    PaymentAttempt,
    PaymentEvent,
    Refund,
)
from payments.services import (
    create_payment_attempt,
    record_verified_online_payment,
    record_verified_refund_completion,
)
from inventory.services import (
    expire_online_reservations,
    move_inventory_to_restricted_bucket,
    release_restricted_inventory,
)
from orders.services import create_order_from_cart
from inventory import services as inventory_services
from payments import services as payment_services


class PaymentLifecycleInventoryIntegrationTests(TestCase):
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
            'payments.services._record_verified_online_payment_transaction',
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
            payment_services._refund_for_capture_locked(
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
            'payments.services._record_verified_online_payment_transaction',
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



class PaymentPostgreSQLConcurrencyTests(TransactionTestCase):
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

