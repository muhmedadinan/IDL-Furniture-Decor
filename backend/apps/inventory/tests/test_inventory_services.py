from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.orders.models import CommerceConfiguration, Order
from apps.returns_refunds.models import CustomerRefundRequest
from apps.inventory.models import InventoryMovement

from apps.category.models import Category
from apps.products.models import Product
from apps.payments.models import (
    PaymentAttempt,
    PaymentEvent,
    Refund,
)
from apps.payments.services import (
    record_verified_online_payment,
    record_verified_refund_completion,
)
from apps.inventory.services import (
    move_inventory_to_restricted_bucket,
    release_restricted_inventory,
)
from apps.payments.tests.helpers import create_legacy_pending_order
from apps.inventory import services as inventory_services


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
        if method != Order.PaymentMethod.RAZORPAY:
            raise AssertionError('This test fixture creates legacy Razorpay Orders.')
        quantity = sum(self.cart.items.values_list('quantity', flat=True))
        return create_legacy_pending_order(
            customer=self.customer, address=self.address, product=self.product,
            quantity=quantity, shipping=shipping,
        )







    def test_legacy_capture_commits_available_stock_without_reservations(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type__in=(
                InventoryMovement.Type.RESERVATION_HOLD,
                InventoryMovement.Type.RESERVATION_RELEASE,
                InventoryMovement.Type.RESERVATION_COMMIT,
            ),
        ).exists())
        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='legacy-capture-001',
            idempotency_key=uuid4(),
        )
        self.assertEqual(result.disposition, 'committed')
        self.assertEqual(result.order.status, Order.Status.CONFIRMED)
        self.assertEqual(result.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(PaymentAttempt.objects.filter(order=order).count(), 1)
        capture = PaymentEvent.objects.get(order=order, provider_capture_id='legacy-capture-001')
        self.assertEqual(capture.processing_status, PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED)
        self.assertFalse(capture.refunds.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 3)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), 1)
        duplicate = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='legacy-capture-001',
        )
        self.assertEqual(duplicate.disposition, 'committed')
        self.assertEqual(PaymentEvent.objects.filter(order=order).count(), 1)
        self.assertFalse(Refund.objects.filter(order=order).exists())

    def test_payment_record_and_stock_commit_roll_back_together(self):
        self.add_to_cart(quantity=2)
        order = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        with patch('apps.inventory.services._movement', side_effect=ValidationError('Injected ledger failure.')):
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
        order = create_legacy_pending_order(
            customer=customer, address=address, product=product, quantity=1,
            shipping=Decimal('0.00'),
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

    @skipUnlessDBFeature('has_select_for_update')
    def test_duplicate_capture_race_commits_stock_once_without_reservations(self):
        category = Category.objects.create(name='Duplicate Capture Race Category')
        product = Product.objects.create(
            name='Duplicate Capture Race Product',
            price=Decimal('100.00'), category=category, stock_quantity=2,
            maximum_quantity_per_customer=2, is_published=True,
        )
        _, order_id = self.make_online_order('duplicate-capture-race', product)
        gate = Barrier(2)

        def capture():
            close_old_connections()
            try:
                gate.wait(timeout=5)
                return record_verified_online_payment(
                    order_id=order_id,
                    provider_reference='same-capture-race',
                    provider_event_id='same-event-race',
                ).disposition
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: capture(), range(2)))

        order = Order.objects.get(pk=order_id)
        product.refresh_from_db()
        self.assertEqual(results, ['committed', 'committed'])
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(PaymentEvent.objects.filter(order=order).count(), 1)
        self.assertFalse(Refund.objects.filter(order=order).exists())
        self.assertEqual(product.stock_quantity, 1)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), 1)

