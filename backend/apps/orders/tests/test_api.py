from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.category.models import Category
from apps.checkout.models import CheckoutIntent
from apps.orders.models import Order, OrderItem, OrderStatusHistory
from apps.returns_refunds.models import CustomerRefundRequest
from apps.inventory.models import InventoryMovement

from apps.products.models import (
    CommerceConfiguration,
    Product,
)
from apps.payments.models import PaymentAttempt, Refund
from apps.wallet.models import WalletHold, WalletTransaction
from apps.wallet.services import credit_wallet, debit_wallet
from apps.checkout.services import create_order_from_cart
from apps.payments.services import record_verified_checkout_intent_capture


class CustomerOrderAPITests(TestCase):
    def setUp(self):
        self.customer = self.create_user('api-customer', 'customer')
        self.other_customer = self.create_user('other-customer', 'customer')
        self.admin = self.create_user('api-admin', 'admin')
        self.address = self.create_address(self.customer, 'API Recipient')
        self.other_address = self.create_address(self.other_customer, 'Other Recipient')
        self.category = Category.objects.create(name='Order API Category')
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.product = Product.objects.create(
            name='Order API Table',
            price=Decimal('100.00'),
            category=self.category,
            stock_quantity=8,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        self.cart = Cart.objects.create(customer=self.customer)
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    @staticmethod
    def create_user(username, role):
        return User.objects.create_user(
            username=username,
            email=f'{username}@example.com',
            password='SecurePassword123!',
            role=role,
        )

    @staticmethod
    def create_address(user, name):
        return Address.objects.create(
            user=user,
            full_name=name,
            phone_number='9876543210',
            address_line_1='5 API Street',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )

    @property
    def orders_url(self):
        return reverse('customer-order-list-create')

    def add_to_cart(self, quantity=1):
        return CartItem.objects.create(cart=self.cart, product=self.product, quantity=quantity)

    def checkout(self, payment_method='cod', address_id=None, extra=None):
        payload = {
            'delivery_address_id': address_id or self.address.pk,
            'payment_method': payment_method,
        }
        if payment_method in {Order.PaymentMethod.RAZORPAY, Order.PaymentMethod.WALLET}:
            payload['idempotency_key'] = str(uuid4())
        payload.update(extra or {})
        return self.client.post(self.orders_url, payload, format='json')

    def test_cod_checkout_uses_configured_shipping_and_commits_stock(self):
        self.add_to_cart(quantity=2)

        response = self.checkout()

        self.assertEqual(response.status_code, 201, response.data)
        order = Order.objects.get()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(order.items_subtotal_inclusive, Decimal('200.00'))
        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('250.00'))
        self.assertEqual(self.product.stock_quantity, 6)
        self.assertEqual(order.customer_name_snapshot, 'API Recipient')
        self.assertFalse(self.cart.items.exists())
        self.assertEqual(response.data['order']['items'][0]['quantity'], 2)
        self.assertFalse(PaymentAttempt.objects.filter(order=order).exists())
        self.assertTrue(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).exists())

    def test_cod_wallet_debit_race_returns_structured_error_and_rolls_back_checkout(self):
        self.add_to_cart(quantity=2)
        before_stock = self.product.stock_quantity
        key = uuid4()
        credit_wallet(
            customer=self.customer,
            amount=Decimal('50.00'),
            reason=WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_seed',
            reference_id='cod-wallet-race',
        )
        # The customer had sufficient funds when Checkout loaded; another debit wins
        # before this request reaches the authoritative locked Wallet debit.
        debit_wallet(
            customer=self.customer,
            amount=Decimal('20.00'),
            idempotency_key=uuid4(),
            reference_type='concurrent_checkout',
            reference_id='race-simulation',
        )

        payload = {
            'wallet_amount_inclusive': '40.00',
            'idempotency_key': str(key),
            'cart_snapshot': [{'product_id': self.product.pk, 'quantity': 2}],
        }
        before_movement_count = InventoryMovement.objects.count()
        response = self.checkout(extra=payload)

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(response.data['success'])
        self.assertEqual(response.data['code'], 'insufficient_wallet_balance')
        self.assertIn('wallet_amount_inclusive', response.data['errors'])
        replay = self.checkout(extra=payload)
        self.assertEqual(replay.status_code, 400, replay.data)
        self.assertEqual(replay.data['code'], 'insufficient_wallet_balance')
        self.assertFalse(Order.objects.filter(customer=self.customer).exists())
        self.assertFalse(OrderItem.objects.exists())
        self.assertFalse(PaymentAttempt.objects.exists())
        self.assertFalse(WalletHold.objects.filter(wallet__customer=self.customer).exists())
        self.assertEqual(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
        ).count(), 1)
        self.assertFalse(WalletTransaction.objects.filter(reference_type='order').exists())
        self.assertEqual(self.customer.wallet.balance, Decimal('30.00'))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, before_stock)
        self.assertTrue(self.cart.items.filter(product=self.product, quantity=2).exists())
        self.assertEqual(InventoryMovement.objects.count(), before_movement_count)

    def test_cod_wallet_checkout_replay_returns_original_order_without_repeating_side_effects(self):
        self.add_to_cart(quantity=2)
        credit_wallet(
            customer=self.customer,
            amount=Decimal('50.00'),
            reason=WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_seed',
            reference_id='cod-wallet-replay',
        )
        key = uuid4()
        payload = {
            'delivery_address_id': self.address.pk,
            'payment_method': Order.PaymentMethod.COD,
            'wallet_amount_inclusive': '25.00',
            'idempotency_key': str(key),
            'cart_snapshot': [{'product_id': self.product.pk, 'quantity': 2}],
        }

        first = self.client.post(self.orders_url, payload, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        order_id = first.data['order']['id']
        self.assertEqual(Order.objects.filter(customer=self.customer).count(), 1)
        self.assertEqual(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
            reference_type='order',
        ).count(), 1)
        self.assertFalse(PaymentAttempt.objects.filter(order_id=order_id).exists())
        movement_count = InventoryMovement.objects.filter(
            order_item__order_id=order_id,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count()
        self.assertEqual(movement_count, 1)
        self.assertFalse(        self.cart.items.exists())
        order = Order.objects.get(pk=order_id)
        self.assertEqual(order.checkout_idempotency_key, key)
        self.assertTrue(order.checkout_request_fingerprint)

        CommerceConfiguration.objects.filter(pk=CommerceConfiguration.SINGLETON_PK).delete()
        replay = self.client.post(self.orders_url, payload, format='json')

        self.assertEqual(replay.status_code, 201, replay.data)
        self.assertEqual(replay.data['order']['id'], order_id)
        self.assertEqual(Order.objects.filter(customer=self.customer).count(), 1)
        self.assertEqual(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
            reference_type='order',
        ).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order_id=order_id,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), movement_count)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 6)
        self.assertEqual(self.customer.wallet.balance, Decimal('25.00'))

    def test_cod_wallet_checkout_rejects_reuse_of_key_for_changed_request(self):
        self.add_to_cart(quantity=2)
        credit_wallet(
            customer=self.customer,
            amount=Decimal('100.00'),
            reason=WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_seed',
            reference_id='cod-wallet-conflict',
        )
        key = uuid4()
        original = {
            'delivery_address_id': self.address.pk,
            'payment_method': Order.PaymentMethod.COD,
            'wallet_amount_inclusive': '25.00',
            'idempotency_key': str(key),
            'cart_snapshot': [{'product_id': self.product.pk, 'quantity': 2}],
        }
        first = self.client.post(self.orders_url, original, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        original_order_id = first.data['order']['id']
        changed_product = Product.objects.create(
            name='Changed Snapshot Product',
            price=Decimal('30.00'),
            category=self.category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        changed_method_request = original.copy()
        changed_method_request.pop('cart_snapshot')
        changed_method_request['payment_method'] = Order.PaymentMethod.RAZORPAY
        changed_requests = (
            {**original, 'delivery_address_id': self.other_address.pk},
            changed_method_request,
            {**original, 'coupon_code': 'CHANGED'},
            {**original, 'wallet_amount_inclusive': '26.00'},
            {**original, 'cart_snapshot': [{'product_id': self.product.pk, 'quantity': 1}]},
            {**original, 'cart_snapshot': [
                {'product_id': self.product.pk, 'quantity': 2},
                {'product_id': changed_product.pk, 'quantity': 1},
            ]},
        )

        for payload in changed_requests:
            with self.subTest(payload=payload):
                response = self.client.post(self.orders_url, payload, format='json')
                self.assertEqual(response.status_code, 409, response.data)
                self.assertEqual(response.data['code'], 'checkout_request_conflict')

        self.assertEqual(Order.objects.filter(customer=self.customer).count(), 1)
        self.assertEqual(Order.objects.get().pk, original_order_id)
        self.assertFalse(CheckoutIntent.objects.exists())
        self.assertFalse(PaymentAttempt.objects.exists())
        self.assertEqual(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
            reference_type='order',
        ).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), 1)

    def test_checkout_charges_discounted_unit_price_and_snapshots_original_price(self):
        self.product.price = Decimal('100.00')
        self.product.discount_percentage = Decimal('20.00')
        self.product.save()
        self.add_to_cart(quantity=2)

        response = self.checkout(payment_method='razorpay')

        self.assertEqual(response.status_code, 201, response.data)
        intent_model = CheckoutIntent.objects.get(pk=response.data['intent']['id'])
        item_model = intent_model.items.get()
        self.assertEqual(intent_model.items_subtotal_inclusive, Decimal('160.00'))
        self.assertEqual(intent_model.razorpay_amount_inclusive, Decimal('210.00'))
        self.assertEqual(item_model.original_unit_price_inclusive, Decimal('100.00'))
        self.assertEqual(item_model.discount_percentage_snapshot, Decimal('20.00'))
        self.assertEqual(item_model.unit_price_inclusive, Decimal('80.00'))
        self.assertEqual(item_model.line_total_inclusive, Decimal('160.00'))

        self.product.price = Decimal('125.00')
        self.product.discount_percentage = Decimal('50.00')
        self.product.save()
        item_model.refresh_from_db()
        self.assertEqual(item_model.original_unit_price_inclusive, Decimal('100.00'))
        self.assertEqual(item_model.discount_percentage_snapshot, Decimal('20.00'))
        self.assertEqual(item_model.unit_price_inclusive, Decimal('80.00'))
        self.assertEqual(item_model.line_total_inclusive, Decimal('160.00'))

    def test_cod_checkout_uses_discounted_total_for_payable_amount(self):
        self.product.discount_percentage = Decimal('25.00')
        self.product.save(update_fields=('discount_percentage',))
        self.add_to_cart(quantity=2)

        response = self.checkout(payment_method='cod')

        self.assertEqual(response.status_code, 201, response.data)
        order = Order.objects.get()
        self.assertEqual(order.items_subtotal_inclusive, Decimal('150.00'))
        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('200.00'))
        self.assertEqual(order.items.get().unit_price_inclusive, Decimal('75.00'))
        self.assertEqual(response.data['order']['items'][0]['unit_price_inclusive'], '75.00')

    def test_internal_order_service_uses_configured_shipping_when_omitted(self):
        self.add_to_cart()

        order = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.COD,
        )

        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('150.00'))

    def test_checkout_returns_service_unavailable_when_configuration_is_missing(self):
        self.add_to_cart()
        CommerceConfiguration.objects.all().delete()

        response = self.checkout()

        self.assertEqual(response.status_code, 503)
        self.assertFalse(Order.objects.exists())
        self.assertTrue(        self.cart.items.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_razorpay_checkout_creates_intent_without_order_or_reservation(self):
        self.add_to_cart(quantity=2)

        response = self.checkout(payment_method='razorpay')

        self.assertEqual(response.status_code, 201, response.data)
        intent = CheckoutIntent.objects.get(pk=response.data['intent']['id'])
        self.product.refresh_from_db()
        self.assertEqual(intent.status, 'active')
        self.assertEqual(intent.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(intent.razorpay_amount_inclusive, Decimal('250.00'))
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 8)
        self.assertEqual(PaymentAttempt.objects.get(checkout_intent=intent).amount, Decimal('250.00'))
        self.assertTrue(        self.cart.items.filter(product=self.product, quantity=2).exists())

    def test_checkout_rejects_client_supplied_amounts(self):
        self.add_to_cart()

        response = self.checkout(extra={
            'shipping_amount_inclusive': '0.00',
            'payable_total_inclusive': '1.00',
            'items_subtotal_inclusive': '1.00',
            'discount_percentage': '99.00',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('shipping_amount_inclusive', response.data['errors'])
        self.assertIn('discount_percentage', response.data['errors'])
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_cod_limit_includes_configured_shipping(self):
        self.product.price = Decimal('9950.01')
        self.product.save(update_fields=('price',))
        self.add_to_cart()

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertIn('payment_method', response.data['errors'])
        self.assertFalse(Order.objects.exists())
        self.assertTrue(self.cart.items.exists())

    def test_cod_at_exactly_ten_thousand_is_allowed(self):
        self.product.price = Decimal('9950.00')
        self.product.save(update_fields=('price',))
        self.add_to_cart()

        response = self.checkout()

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            Order.objects.get().payable_total_inclusive,
            Decimal('10000.00'),
        )

    def test_shipping_change_applies_only_to_new_orders(self):
        self.add_to_cart()
        first_response = self.checkout()
        self.assertEqual(first_response.status_code, 201, first_response.data)
        first_order = Order.objects.get(pk=first_response.data['order']['id'])

        admin_client = APIClient()
        admin_client.force_authenticate(self.admin)
        config_response = admin_client.patch(
            reverse('admin-shipping-configuration'),
            {'shipping_amount_inclusive': '73.25'},
            format='json',
        )
        self.assertEqual(config_response.status_code, 200, config_response.data)

        self.add_to_cart()
        second_response = self.checkout()
        self.assertEqual(second_response.status_code, 201, second_response.data)
        second_order = Order.objects.get(pk=second_response.data['order']['id'])

        first_order.refresh_from_db()
        self.assertEqual(first_order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(first_order.payable_total_inclusive, Decimal('150.00'))
        self.assertEqual(second_order.shipping_amount_inclusive, Decimal('73.25'))
        self.assertEqual(second_order.payable_total_inclusive, Decimal('173.25'))

    def test_empty_cart_is_rejected(self):
        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_foreign_or_missing_saved_address_is_rejected(self):
        self.add_to_cart()

        foreign_response = self.checkout(address_id=self.other_address.pk)
        missing_response = self.checkout(address_id=999999)

        self.assertEqual(foreign_response.status_code, 400)
        self.assertEqual(missing_response.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_inactive_product_is_rejected(self):
        self.add_to_cart()
        self.category.is_active = False
        self.category.save(update_fields=('is_active',))

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_insufficient_stock_is_rejected_without_clearing_cart(self):
        self.product.stock_quantity = 2
        self.product.save(update_fields=('stock_quantity',))
        self.add_to_cart(quantity=3)

        response = self.checkout(payment_method='razorpay')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertTrue(self.cart.items.exists())

    def test_unpublished_product_is_rejected(self):
        self.add_to_cart()
        self.product.is_published = False
        self.product.save(update_fields=('is_published',))

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_product_per_order_quantity_limit_is_enforced(self):
        self.add_to_cart(quantity=6)

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertTrue(self.cart.items.exists())

    def test_duplicate_checkout_does_not_create_second_order(self):
        self.add_to_cart()

        first = self.checkout()
        second = self.checkout()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(Order.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 7)

    def test_checkout_ledger_failure_rolls_back_order_stock_and_cart(self):
        self.add_to_cart()

        with patch(
            'apps.inventory.services._movement',
            side_effect=ValidationError('Injected ledger failure.'),
        ):
            response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 8)
        self.assertTrue(self.cart.items.exists())

    def test_customer_can_list_and_retrieve_only_owned_orders(self):
        self.add_to_cart()
        response = self.checkout()
        order_id = response.data['order']['id']

        listing = self.client.get(self.orders_url)
        details = self.client.get(reverse('customer-order-detail', args=(order_id,)))
        history = self.client.get(reverse('customer-order-history', args=(order_id,)))
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.data['orders']), 1)
        self.assertEqual(details.status_code, 200)
        self.assertEqual(details.data['order']['id'], order_id)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.data['history'][0]['new_status'], Order.Status.CONFIRMED)

        self.client.force_authenticate(self.other_customer)
        foreign_detail = self.client.get(reverse('customer-order-detail', args=(order_id,)))
        foreign_history = self.client.get(reverse('customer-order-history', args=(order_id,)))
        foreign_listing = self.client.get(self.orders_url)
        self.assertEqual(foreign_detail.status_code, 404)
        self.assertEqual(foreign_history.status_code, 404)
        self.assertEqual(foreign_listing.data['orders'], [])

    def test_customer_cannot_cancel_another_customers_order(self):
        order = self.place_cod_order()
        self.client.force_authenticate(self.other_customer)

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertFalse(order.status_history.filter(
            new_status=Order.Status.CANCELLED,
        ).exists())

    def test_only_authenticated_customers_can_access_order_api(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.orders_url).status_code, 401)

        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(self.orders_url).status_code, 403)
        self.assertEqual(self.client.post(self.orders_url, {}, format='json').status_code, 403)

    def place_cod_order(self):
        self.add_to_cart()
        response = self.checkout()
        self.assertEqual(response.status_code, 201, response.data)
        return Order.objects.get(pk=response.data['order']['id'])

    def cancel(self, order, reason, *, explanation=None, idempotency_key=None):
        payload = {
            'reason': reason,
            'idempotency_key': str(idempotency_key or uuid4()),
        }
        if explanation is not None:
            payload['explanation'] = explanation
        return self.client.post(
            reverse('customer-order-cancel', args=(order.pk,)),
            payload,
            format='json',
        )

    def test_all_five_approved_cancellation_reasons_are_accepted_and_audited(self):
        valid_reasons = (
            'Ordered by mistake',
            'Found a better price',
            'Delivery taking too long',
            'No longer needed',
            'Other',
        )
        for reason in valid_reasons:
            with self.subTest(reason=reason):
                order = self.place_cod_order()
                explanation = 'Room layout changed' if reason == 'Other' else None
                response = self.cancel(order, reason, explanation=explanation)

                self.assertEqual(response.status_code, 200, response.data)
                cancelled = Order.objects.get(pk=order.pk)
                expected_reason = (
                    'Other\nExplanation: Room layout changed'
                    if reason == 'Other'
                    else reason
                )
                self.assertEqual(cancelled.status, Order.Status.CANCELLED)
                self.assertEqual(cancelled.cancellation_reason, expected_reason)
                history = cancelled.status_history.get(new_status=Order.Status.CANCELLED)
                self.assertEqual(history.reason, expected_reason)
                self.assertEqual(self.product.stock_quantity, 8)

    def test_arbitrary_cancellation_reason_is_rejected(self):
        order = self.place_cod_order()

        response = self.cancel(order, 'Please accept any text')

        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertFalse(order.status_history.filter(new_status=Order.Status.CANCELLED).exists())

    def test_other_requires_a_nonblank_explanation(self):
        order_without_explanation = self.place_cod_order()
        missing = self.cancel(order_without_explanation, 'Other')
        self.assertEqual(missing.status_code, 400)
        self.assertIn('explanation', missing.data['errors'])
        order_without_explanation.refresh_from_db()
        self.assertEqual(order_without_explanation.status, Order.Status.CONFIRMED)

        order_with_spaces = self.place_cod_order()
        whitespace = self.cancel(order_with_spaces, 'Other', explanation=' \t  ')
        self.assertEqual(whitespace.status_code, 400)
        self.assertIn('explanation', whitespace.data['errors'])
        order_with_spaces.refresh_from_db()
        self.assertEqual(order_with_spaces.status, Order.Status.CONFIRMED)

    def test_other_explanation_is_trimmed_and_recorded_in_order_history(self):
        order = self.place_cod_order()

        response = self.cancel(order, 'Other', explanation='  Changed my mind  ')

        self.assertEqual(response.status_code, 200, response.data)
        expected = 'Other\nExplanation: Changed my mind'
        self.assertEqual(response.data['order']['cancellation_reason'], expected)
        history = OrderStatusHistory.objects.get(
            order=order,
            new_status=Order.Status.CANCELLED,
        )
        self.assertEqual(history.reason, expected)

    def test_optional_explanation_for_standard_reason_is_not_required(self):
        order = self.place_cod_order()

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['order']['cancellation_reason'], 'No longer needed')

    def test_customer_cancellation_is_rejected_after_shipment_handoff(self):
        order = self.place_cod_order()
        order.transition_to(
            Order.Status.PROCESSING,
            actor=self.admin,
            idempotency_key=uuid4(),
        )
        order.transition_to(
            Order.Status.SHIPPED,
            actor=self.admin,
            idempotency_key=uuid4(),
        )

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SHIPPED)
        self.assertFalse(order.status_history.filter(new_status=Order.Status.CANCELLED).exists())

    def test_customer_can_cancel_while_processing_before_shipment_handoff(self):
        order = self.place_cod_order()
        order.transition_to(
            Order.Status.PROCESSING,
            actor=self.admin,
            idempotency_key=uuid4(),
        )

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 200, response.data)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

    def test_replayed_customer_cancellation_does_not_duplicate_restoration(self):
        order = self.place_cod_order()
        key = uuid4()

        first = self.cancel(order, 'Ordered by mistake', idempotency_key=key)
        replay = self.cancel(order, 'Ordered by mistake', idempotency_key=key)

        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(
            OrderStatusHistory.objects.filter(
                order=order,
                new_status=Order.Status.CANCELLED,
            ).count(),
            1,
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 8)

    def test_back_to_checkout_explicitly_expires_intent_without_refund(self):
        self.add_to_cart()
        response = self.checkout(payment_method='razorpay')
        intent = CheckoutIntent.objects.get(pk=response.data['intent']['id'])
        cancelled = self.client.post(
            reverse('customer-checkout-intent-cancel', args=(intent.pk,)),
            {}, format='json',
        )

        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 8)
        intent.refresh_from_db()
        self.assertEqual(intent.status, CheckoutIntent.Status.EXPIRED)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(Refund.objects.exists())
        self.assertTrue(self.cart.items.exists())

    def test_cancelling_paid_online_order_credits_wallet_and_restores_stock(self):
        self.add_to_cart()
        response = self.checkout(payment_method='razorpay')
        intent = CheckoutIntent.objects.get(pk=response.data['intent']['id'])
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        attempt.provider_order_id = 'order_api_test_capture'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        order = record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference='api-test-capture-1',
            provider_event_id='api-test-event-1',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
        )

        cancelled = self.cancel(order, 'Ordered by mistake')

        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.product.stock_quantity, 8)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        refund_credit = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_type='order_pre_shipment_cancellation',
            reference_id=str(order.pk),
        )
        self.assertEqual(refund_credit.amount, order.payable_total_inclusive)
        self.assertFalse(Refund.objects.filter(order=order).exists())


class CodWalletCheckoutConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_identical_cod_wallet_requests_return_one_order(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        customer = User.objects.create_user(
            username='cod-wallet-concurrent',
            email='cod-wallet-concurrent@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Concurrent Wallet Buyer',
            phone_number='9876543210',
            address_line_1='12 Concurrent Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        category = Category.objects.create(name='COD Wallet Concurrency Category')
        product = Product.objects.create(
            name='COD Wallet Concurrency Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=3,
            maximum_quantity_per_customer=3,
            is_published=True,
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=2)
        credit_wallet(
            customer=customer,
            amount=Decimal('50.00'),
            reason=WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_seed',
            reference_id='cod-wallet-concurrency',
        )
        key = str(uuid4())
        payload = {
            'delivery_address_id': address.pk,
            'payment_method': Order.PaymentMethod.COD,
            'wallet_amount_inclusive': '25.00',
            'idempotency_key': key,
            'cart_snapshot': [{'product_id': product.pk, 'quantity': 2}],
        }
        gate = Barrier(2)

        def submit_checkout():
            close_old_connections()
            try:
                request_customer = User.objects.get(pk=customer.pk)
                client = APIClient()
                client.force_authenticate(request_customer)
                gate.wait(timeout=10)
                response = client.post('/api/orders/', payload, format='json')
                return response.status_code, response.data
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(lambda _: submit_checkout(), range(2)))

        self.assertTrue(all(status_code == 201 for status_code, _ in responses), responses)
        order_ids = [data['order']['id'] for _, data in responses]
        self.assertEqual(order_ids[0], order_ids[1])
        self.assertEqual(Order.objects.filter(customer=customer).count(), 1)
        self.assertEqual(WalletTransaction.objects.filter(
            wallet__customer=customer,
            reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT,
            reference_type='order',
        ).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order_id=order_ids[0],
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), 1)
        product.refresh_from_db()
        self.assertEqual(product.stock_quantity, 1)

