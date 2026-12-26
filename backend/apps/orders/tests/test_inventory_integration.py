from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.category.models import Category
from apps.checkout.models import CheckoutIntent
from apps.orders.models import Order
from apps.returns_refunds.models import CustomerRefundRequest
from apps.inventory.models import InventoryMovement

from apps.products.models import (
    CommerceConfiguration,
    Product,
)
from apps.payments.models import PaymentAttempt, PaymentEvent, Refund
from apps.wallet.models import WalletTransaction
from apps.inventory.services import (
    move_inventory_to_restricted_bucket,
    release_restricted_inventory,
)
from apps.checkout.services import (
    cancel_checkout_intent,
    create_order_from_cart,
)
from apps.payments.services import record_verified_checkout_intent_capture
from apps.inventory import services as inventory_services

class OrderInventoryIntegrationTests(TestCase):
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

    def capture_intent(self, intent, provider_reference):
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        if not attempt.provider_order_id:
            attempt.provider_order_id = f'order_integration_{intent.pk}'
            attempt.save(update_fields={'provider_order_id', 'updated_at'})
        return record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference=provider_reference,
            provider_event_id=f'event-{provider_reference}',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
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

    def test_online_checkout_creates_intent_without_reserving_stock_or_clearing_cart(self):
        stale_product = self.product
        self.add_to_cart(quantity=3)
        intent = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        self.product.refresh_from_db()

        self.assertIsInstance(intent, CheckoutIntent)
        self.assertEqual(intent.status, CheckoutIntent.Status.ACTIVE)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(intent.items.get().quantity, 3)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.available_stock, 5)
        self.assertEqual(        self.cart.items.get().quantity, 3)

        stale_product.name = 'Renamed Inventory Service Chair'
        stale_product.save(update_fields={'name'})
        self.product.refresh_from_db()

    def test_cod_can_sell_stock_during_payment_and_capture_is_compensated(self):
        self.product.stock_quantity = 2
        self.product.save(update_fields={'stock_quantity'})
        self.add_to_cart(quantity=2)
        intent = self.create_from_cart(Order.PaymentMethod.RAZORPAY)

        other = self.make_customer('inventory-customer-two')
        other_address = self.make_address(other)
        other_cart = Cart.objects.create(customer=other)
        CartItem.objects.create(cart=other_cart, product=self.product, quantity=1)
        cod_order = create_order_from_cart(
            customer=other,
            delivery_address=other_address,
            payment_method=Order.PaymentMethod.COD,
        )
        self.assertEqual(cod_order.status, Order.Status.CONFIRMED)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 1)
        self.assertEqual(Order.objects.count(), 1)
        self.assertFalse(other_cart.items.exists())
        self.assertIsNone(self.capture_intent(intent, 'capture-after-cod-sale'))
        self.assertEqual(
            PaymentEvent.objects.get(checkout_intent=intent).processing_status,
            PaymentEvent.ProcessingStatus.WALLET_CREDITED,
        )
        self.assertEqual(Order.objects.filter(checkout_intent=intent).count(), 0)

    def test_cancelling_paid_online_order_restores_stock_and_credits_wallet_once(self):
        self.add_to_cart(quantity=2)
        intent = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        order = self.capture_intent(intent, 'capture-cancel-paid-001')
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
        self.assertEqual(cancelled.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(capture.processing_status, PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED)
        self.assertFalse(capture.refunds.exists())
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        refund_credit = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        )
        self.assertEqual(refund_credit.amount, order.payable_total_inclusive)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item=order.items.get(),
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)
        self.assertEqual(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        ).count(), 1)

    def test_admin_cancellation_of_paid_online_order_creates_wallet_request(self):
        self.add_to_cart(quantity=1)
        intent = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        order = self.capture_intent(intent, 'capture-admin-cancel-001')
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
        refund_request = CustomerRefundRequest.objects.get(order=order)

        self.assertEqual(cancelled.status, Order.Status.CANCELLED)
        self.assertEqual(cancelled.payment_status, Order.PaymentStatus.PAID)
        self.assertFalse(Refund.objects.filter(payment_event=capture).exists())
        self.assertEqual(refund_request.source, CustomerRefundRequest.Source.ADMIN)
        self.assertEqual(refund_request.customer_id, self.customer.pk)
        self.assertEqual(refund_request.status, CustomerRefundRequest.Status.PENDING_REVIEW)

    def test_unavailable_and_invalid_quantities_leave_cart_and_stock_unchanged(self):
        self.add_to_cart(quantity=1)
        self.product.is_published = False
        self.product.save(update_fields={'is_published'})
        with self.assertRaises(ValidationError):
            self.create_from_cart(Order.PaymentMethod.COD)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertTrue(        self.cart.items.exists())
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
        self.assertTrue(self.        cart.items.exists())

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

        with patch('apps.inventory.services._movement', side_effect=fail_after_first):
            with self.assertRaises(ValidationError):
                self.create_from_cart(Order.PaymentMethod.COD)

        self.assertEqual(seen_product_ids, sorted(seen_product_ids))
        self.product.refresh_from_db()
        second_product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(second_product.stock_quantity, 4)
        self.assertEqual(Order.objects.count(), 0)
        self.assertTrue(        self.cart.items.exists())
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

    def test_customer_explicitly_expires_unpaid_intent_without_stock_or_cart_changes(self):
        self.add_to_cart(quantity=2)
        intent = self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        cancel_checkout_intent(intent_id=intent.pk, customer=self.customer)
        intent.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(intent.status, CheckoutIntent.Status.EXPIRED)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertTrue(self.cart.items.filter(product=self.product, quantity=2).exists())
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order__checkout_intent=intent,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists())

class OrderPostgreSQLConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )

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
