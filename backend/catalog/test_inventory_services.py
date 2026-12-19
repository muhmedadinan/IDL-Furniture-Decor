from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Address, User
from cart.models import Cart, CartItem
from orders.models import CustomerRefundRequest, Order
from inventory.models import InventoryMovement, InventoryReservation

from .models import (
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







    def test_reservation_expiry_releases_stock_and_late_payment_requires_refund(self):
        self.add_to_cart(quantity=2)
        fixed_now = timezone.now()
        with patch('inventory.services.timezone.now', return_value=fixed_now):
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

    def test_payment_record_and_stock_commit_roll_back_together(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        with patch('inventory.services._movement', side_effect=ValidationError('Injected ledger failure.')):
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

