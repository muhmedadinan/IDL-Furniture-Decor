import hashlib
import hmac
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import resolve, reverse
from unittest.mock import patch
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.category.models import Category
from apps.products.models import CommerceConfiguration, Product
from apps.coupons.models import Coupon
from apps.coupons.services import calculate_coupon_discount
from apps.inventory.models import InventoryMovement
from apps.checkout.models import CheckoutIntent, CheckoutIntentItem
from apps.checkout.serializers import CheckoutIntentSerializer
from apps.checkout.services import (
    CheckoutIntentReplayConflict,
    cancel_checkout_intent,
    create_order_from_cart,
)
from apps.orders.models import Order, OrderItem
from apps.payments.models import PaymentAttempt, PaymentEvent
from apps.payments.services import record_verified_checkout_intent_capture
from apps.wallet.models import Wallet, WalletHold, WalletTransaction
from apps.wallet.services import (
    InsufficientWalletBalance,
    credit_wallet,
    debit_wallet,
)


class CheckoutIntentLifecycleTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='intent-customer',
            email='intent-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Intent Recipient',
            phone_number='9876543210',
            address_line_1='5 Intent Street',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        self.category = Category.objects.create(name='Intent Category')
        self.product = Product.objects.create(
            name='Intent Table',
            price=Decimal('100.00'),
            category=self.category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.cart = Cart.objects.create(customer=self.customer)

    def add_to_cart(self, quantity=1):
        return CartItem.objects.create(cart=self.cart, product=self.product, quantity=quantity)

    def start_online_checkout(self, *, quantity=1, wallet_amount=Decimal('0.00')):
        row = self.add_to_cart(quantity)
        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            wallet_amount_inclusive=wallet_amount,
            idempotency_key=uuid4(),
        )
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        attempt.provider_order_id = f'order_test_{intent.pk}'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        return intent, row

    def create_intent_with_key(self, key, *, quantity=1, wallet_amount=Decimal('0.00')):
        if wallet_amount > 0:
            credit_wallet(
                customer=self.customer,
                amount=Decimal('100.00'),
                reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
                idempotency_key=uuid4(),
                reference_type='test_refund',
                reference_id=f'intent-seed-{key}',
            )
        row = self.add_to_cart(quantity)
        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            wallet_amount_inclusive=wallet_amount,
            idempotency_key=key,
        )
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        attempt.provider_order_id = f'order_test_{intent.pk}'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        return intent, row

    def capture(self, intent, provider_reference='intent-capture-1'):
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        return record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference=provider_reference,
            provider_event_id=f'event-{provider_reference}',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
        )

    def capture_amount(self, intent, amount, provider_reference):
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        return record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference=provider_reference,
            provider_event_id=f'event-{provider_reference}',
            captured_amount=amount,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
        )

    def post_verified_capture(self, client, intent, provider_payment_id):
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        attempt.provider_order_id = 'order_test_1'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        secret = 'checkout-intent-test-secret'
        signature = hmac.new(
            secret.encode(),
            f'{attempt.provider_order_id}|{provider_payment_id}'.encode(),
            hashlib.sha256,
        ).hexdigest()
        payment = {
            'id': provider_payment_id,
            'order_id': attempt.provider_order_id,
            'status': 'captured',
            'currency': attempt.currency,
            'amount': int(intent.razorpay_amount_inclusive * 100),
        }
        with (
            patch(
                'apps.payments.razorpay_services.get_razorpay_config',
                return_value=SimpleNamespace(key_secret=secret),
            ),
            patch(
                'apps.payments.razorpay_provider.RazorpayClient.fetch_payment',
                return_value=payment,
            ),
        ):
            return client.post(reverse('customer-razorpay-intent-payment-verify', args=(intent.pk,)), {
                'razorpay_order_id': attempt.provider_order_id,
                'razorpay_payment_id': provider_payment_id,
                'razorpay_signature': signature,
            }, format='json')

    def test_online_checkout_creates_only_an_intent_without_reserving_or_clearing_cart(self):
        intent, _ = self.start_online_checkout(quantity=2)

        self.product.refresh_from_db()
        self.assertIsInstance(intent, CheckoutIntent)
        self.assertEqual(intent.status, CheckoutIntent.Status.ACTIVE)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(PaymentAttempt.objects.get(checkout_intent=intent).amount, Decimal('250.00'))
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertTrue(self.cart.items.filter(product=self.product, quantity=2).exists())

    def test_active_intent_replay_with_unchanged_address_and_cart_returns_same_intent(self):
        key = uuid4()
        intent, row = self.create_intent_with_key(key, quantity=2)

        replay = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            idempotency_key=key,
        )

        self.assertEqual(replay.pk, intent.pk)
        self.assertEqual(replay.status, CheckoutIntent.Status.ACTIVE)
        self.assertEqual(CheckoutIntent.objects.filter(idempotency_key=key).count(), 1)
        self.assertEqual(list(replay.items.values_list('cart_item_id_snapshot', 'product_id', 'quantity')),
                         [(row.pk, self.product.pk, 2)])

    def test_active_intent_replay_with_changed_address_returns_conflict(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        alternate_address = Address.objects.create(
            user=self.customer,
            full_name='Alternate Recipient',
            phone_number='9876543211',
            address_line_1='6 Intent Street',
            city='Kochi',
            state='Kerala',
            postal_code='682002',
            country='India',
        )
        client = APIClient()
        client.force_authenticate(user=self.customer)

        response = client.post(reverse('customer-order-list-create'), {
            'delivery_address_id': alternate_address.pk,
            'payment_method': Order.PaymentMethod.RAZORPAY,
            'idempotency_key': str(key),
        }, format='json')

        self.assertEqual(response.status_code, 409)
        self.assertIn('explicitly cancel', response.data['message'].lower())
        self.assertEqual(response.data['errors']['idempotency_key'][0],
                         'The active checkout address or cart has changed. Explicitly cancel this checkout intent before starting a new attempt.')
        self.assertEqual(response.data['conflicting_intent'], {
            'id': intent.pk,
            'status': CheckoutIntent.Status.ACTIVE,
        })
        self.assertEqual(CheckoutIntent.objects.filter(idempotency_key=key).count(), 1)
        self.assertEqual(CheckoutIntent.objects.get(pk=intent.pk).status, CheckoutIntent.Status.ACTIVE)
        self.assertEqual(PaymentAttempt.objects.filter(checkout_intent=intent).count(), 1)
        self.assertFalse(Order.objects.exists())

    def test_active_intent_cart_conflict_api_returns_only_the_locked_intent_identity(self):
        key = uuid4()
        wallet_amount = Decimal('25.00')
        intent, row = self.create_intent_with_key(key, wallet_amount=wallet_amount)
        row.quantity = 2
        row.save(update_fields={'quantity', 'updated_at'})
        client = APIClient()
        client.force_authenticate(user=self.customer)

        response = client.post(reverse('customer-order-list-create'), {
            'delivery_address_id': self.address.pk,
            'payment_method': Order.PaymentMethod.RAZORPAY,
            'wallet_amount_inclusive': str(wallet_amount),
            'idempotency_key': str(key),
        }, format='json')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['message'],
                         'The active checkout no longer matches your address or cart. Explicitly cancel it before starting a new attempt.')
        self.assertEqual(response.data['conflicting_intent'], {
            'id': intent.pk,
            'status': CheckoutIntent.Status.ACTIVE,
        })
        self.assertEqual(CheckoutIntent.objects.filter(idempotency_key=key).count(), 1)
        self.assertEqual(PaymentAttempt.objects.filter(checkout_intent=intent).count(), 1)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(WalletHold.objects.filter(checkout_intent=intent).count(), 1)
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet).count(), 1)
        self.assertFalse(WalletTransaction.objects.filter(
            wallet=wallet,
            entry_type=WalletTransaction.EntryType.DEBIT,
        ).exists())

    def test_replay_conflict_never_exposes_another_customers_intent_id(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        other_customer = User.objects.create_user(
            username='other-intent-customer',
            email='other-intent-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        client = APIClient()
        client.force_authenticate(user=other_customer)

        response = client.post(reverse('customer-order-list-create'), {
            'delivery_address_id': self.address.pk,
            'payment_method': Order.PaymentMethod.RAZORPAY,
            'idempotency_key': str(key),
        }, format='json')

        self.assertNotEqual(response.status_code, 409)
        self.assertNotIn('conflicting_intent', response.data)
        self.assertNotIn(str(intent.pk), str(response.data))

    def test_active_intent_replay_after_product_is_added_conflicts(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        added_product = Product.objects.create(
            name='Intent Chair',
            price=Decimal('80.00'),
            category=self.category,
            stock_quantity=4,
            maximum_quantity_per_customer=4,
            is_published=True,
        )
        CartItem.objects.create(cart=self.cart, product=added_product, quantity=1)

        with self.assertRaises(CheckoutIntentReplayConflict):
            create_order_from_cart(
                customer=self.customer,
                delivery_address=self.address,
                payment_method=Order.PaymentMethod.RAZORPAY,
                idempotency_key=key,
            )

        self.assertEqual(CheckoutIntent.objects.filter(idempotency_key=key).count(), 1)
        self.assertEqual(intent.status, CheckoutIntent.Status.ACTIVE)

    def test_active_intent_replay_after_cart_quantity_changes_conflicts(self):
        key = uuid4()
        intent, row = self.create_intent_with_key(key, quantity=1)
        row.quantity = 2
        row.save(update_fields={'quantity', 'updated_at'})

        with self.assertRaises(CheckoutIntentReplayConflict):
            create_order_from_cart(
                customer=self.customer,
                delivery_address=self.address,
                payment_method=Order.PaymentMethod.RAZORPAY,
                idempotency_key=key,
            )

        self.assertEqual(CheckoutIntent.objects.filter(idempotency_key=key).count(), 1)
        self.assertEqual(CheckoutIntent.objects.get(pk=intent.pk).status, CheckoutIntent.Status.ACTIVE)

    def test_active_intent_replay_after_cart_item_is_removed_conflicts(self):
        key = uuid4()
        intent, row = self.create_intent_with_key(key)
        row.delete()

        with self.assertRaises(CheckoutIntentReplayConflict):
            create_order_from_cart(
                customer=self.customer,
                delivery_address=self.address,
                payment_method=Order.PaymentMethod.RAZORPAY,
                idempotency_key=key,
            )

        self.assertEqual(CheckoutIntent.objects.filter(idempotency_key=key).count(), 1)
        self.assertEqual(CheckoutIntent.objects.get(pk=intent.pk).status, CheckoutIntent.Status.ACTIVE)

    def test_terminal_fulfilled_intent_replay_returns_same_order_after_cart_was_consumed(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        order = self.capture(intent, 'terminal-fulfilment-capture')
        self.assertEqual(intent.status, CheckoutIntent.Status.ACTIVE)

        replay = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            idempotency_key=key,
        )

        self.assertEqual(replay.pk, intent.pk)
        self.assertEqual(replay.status, CheckoutIntent.Status.FULFILLED)
        self.assertEqual(Order.objects.filter(checkout_intent=intent).count(), 1)
        self.assertEqual(Order.objects.get(checkout_intent=intent).pk, order.pk)

    def test_api_replay_of_fulfilled_intent_returns_the_existing_order(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        order = self.capture(intent, 'api-terminal-fulfilment-capture')
        client = APIClient()
        client.force_authenticate(user=self.customer)

        response = client.post(reverse('customer-order-list-create'), {
            'delivery_address_id': self.address.pk,
            'payment_method': Order.PaymentMethod.RAZORPAY,
            'idempotency_key': str(key),
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['order']['id'], order.pk)
        self.assertEqual(response.data['message'], 'Checkout completed successfully.')
        self.assertNotIn('disposition', response.data)
        self.assertEqual(Order.objects.filter(checkout_intent=intent).count(), 1)

    def test_terminal_wallet_compensated_intent_replay_does_not_credit_again(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        self.product.stock_quantity = 0
        self.product.save(update_fields={'stock_quantity'})
        self.assertIsNone(self.capture(intent, 'terminal-wallet-compensation-capture'))
        intent.refresh_from_db()
        wallet = Wallet.objects.get(customer=self.customer)
        original_balance = wallet.balance
        original_transaction_count = WalletTransaction.objects.filter(wallet=wallet).count()
        added_product = Product.objects.create(
            name='Post-compensation Item',
            price=Decimal('80.00'),
            category=self.category,
            stock_quantity=4,
            maximum_quantity_per_customer=4,
            is_published=True,
        )
        CartItem.objects.create(cart=self.cart, product=added_product, quantity=1)

        replay = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            idempotency_key=key,
        )

        wallet.refresh_from_db()
        self.assertEqual(replay.pk, intent.pk)
        self.assertEqual(replay.status, CheckoutIntent.Status.WALLET_CREDITED)
        self.assertEqual(wallet.balance, original_balance)
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet).count(), original_transaction_count)
        self.assertFalse(Order.objects.filter(checkout_intent=intent).exists())

    def test_lost_verification_response_replay_confirms_wallet_compensation_once(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        self.product.stock_quantity = 0
        self.product.save(update_fields={'stock_quantity'})
        client = APIClient()
        client.force_authenticate(user=self.customer)

        # The server commits capture and compensation, but the original response is discarded.
        self.post_verified_capture(client, intent, 'lost_response_shortage_capture')
        intent.refresh_from_db()
        wallet = Wallet.objects.get(customer=self.customer)
        original_balance = wallet.balance
        original_transaction_count = WalletTransaction.objects.filter(wallet=wallet).count()

        replay = client.post(reverse('customer-order-list-create'), {
            'delivery_address_id': self.address.pk,
            'payment_method': Order.PaymentMethod.RAZORPAY,
            'idempotency_key': str(key),
        }, format='json')

        wallet.refresh_from_db()
        event = PaymentEvent.objects.get(checkout_intent=intent)
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.data['success'])
        self.assertEqual(replay.data['disposition'], 'wallet_credited')
        self.assertEqual(replay.data['intent']['id'], intent.pk)
        self.assertEqual(replay.data['intent']['status'], CheckoutIntent.Status.WALLET_CREDITED)
        self.assertEqual(replay.data['credited_amount_inclusive'], str(intent.razorpay_amount_inclusive))
        self.assertIn('credited to your Wallet', replay.data['message'])
        self.assertIn('No Order was created', replay.data['message'])
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.WALLET_CREDITED)
        self.assertEqual(wallet.balance, original_balance)
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet).count(), original_transaction_count)
        self.assertEqual(WalletTransaction.objects.filter(
            reference_type='payment_capture', reference_id='lost_response_shortage_capture',
        ).count(), 1)
        self.assertFalse(Order.objects.filter(checkout_intent=intent).exists())

    def test_replay_of_reconciliation_required_capture_never_reports_wallet_credit(self):
        key = uuid4()
        intent, _ = self.create_intent_with_key(key)
        cancel_checkout_intent(intent_id=intent.pk, customer=self.customer)
        self.capture_amount(
            intent,
            intent.razorpay_amount_inclusive + Decimal('25.00'),
            'reconciliation-only-capture',
        )
        client = APIClient()
        client.force_authenticate(user=self.customer)

        response = client.post(reverse('customer-order-list-create'), {
            'delivery_address_id': self.address.pk,
            'payment_method': Order.PaymentMethod.RAZORPAY,
            'idempotency_key': str(key),
        }, format='json')

        event = PaymentEvent.objects.get(checkout_intent=intent)
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.data['success'])
        self.assertEqual(response.data['disposition'], 'reconciliation_required')
        self.assertNotEqual(response.data['disposition'], 'wallet_credited')
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED)
        self.assertFalse(WalletTransaction.objects.exists())
        self.assertFalse(Order.objects.filter(checkout_intent=intent).exists())

    def test_verified_capture_fulfils_once_and_consumes_only_the_snapshot_quantity(self):
        intent, original_row = self.start_online_checkout(quantity=1)
        original_row.quantity = 3
        original_row.save(update_fields={'quantity', 'updated_at'})

        order = self.capture(intent)

        self.product.refresh_from_db()
        original_row.refresh_from_db()
        intent.refresh_from_db()
        event = PaymentEvent.objects.get(checkout_intent=intent)
        self.assertEqual(order.checkout_intent_id, intent.pk)
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.product.stock_quantity, 4)
        self.assertEqual(original_row.quantity, 2)
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), 1)

        replay = self.capture(intent)

        self.assertEqual(replay.pk, order.pk)
        self.assertEqual(Order.objects.filter(checkout_intent=intent).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(order_item__order=order).count(), 1)

    def test_shortage_after_capture_creates_no_order_or_partial_movement_and_credits_once(self):
        intent, _ = self.start_online_checkout(quantity=1)
        self.product.stock_quantity = 0
        self.product.save(update_fields={'stock_quantity'})

        self.assertIsNone(self.capture(intent))

        event = PaymentEvent.objects.get(checkout_intent=intent)
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.WALLET_CREDITED)
        self.assertEqual(wallet.balance, intent.razorpay_amount_inclusive)
        self.assertFalse(InventoryMovement.objects.filter(
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).exists())
        self.capture(intent)
        wallet.refresh_from_db()
        self.assertEqual(wallet.balance, intent.razorpay_amount_inclusive)
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet).count(), 1)

    def test_distinct_second_capture_is_credited_without_a_second_order(self):
        intent, _ = self.start_online_checkout(quantity=1)
        first_order = self.capture(intent, 'first-capture-for-intent')
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)

        self.assertIsNone(record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference='additional-capture-for-intent',
            provider_event_id='event-additional-capture-for-intent',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
        ))

        event = PaymentEvent.objects.get(provider_capture_id='additional-capture-for-intent')
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.WALLET_CREDITED)
        self.assertEqual(Order.objects.filter(checkout_intent=intent).count(), 1)
        self.assertEqual(Order.objects.get(checkout_intent=intent).pk, first_order.pk)
        self.assertEqual(wallet.balance, intent.razorpay_amount_inclusive)
        self.assertEqual(
            WalletTransaction.objects.filter(
                reason=WalletTransaction.Reason.ADDITIONAL_CAPTURE_AUTO_REFUND,
            ).count(),
            1,
        )

    def test_explicit_intent_cancellation_releases_hold_and_late_capture_is_credited(self):
        credit_wallet(
            customer=self.customer,
            amount=Decimal('80.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='initial',
        )
        intent, _ = self.start_online_checkout(quantity=1, wallet_amount=Decimal('50.00'))
        hold = WalletHold.objects.get(checkout_intent=intent)
        self.assertEqual(hold.status, WalletHold.Status.ACTIVE)

        cancel_checkout_intent(intent_id=intent.pk, customer=self.customer)
        hold.refresh_from_db()
        intent.refresh_from_db()
        self.assertEqual(intent.status, CheckoutIntent.Status.EXPIRED)
        self.assertEqual(hold.status, WalletHold.Status.RELEASED)
        self.assertIsNone(self.capture(intent, 'late-capture-1'))

        event = PaymentEvent.objects.get(checkout_intent=intent)
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.WALLET_CREDITED)
        self.assertEqual(wallet.balance, Decimal('80.00') + intent.razorpay_amount_inclusive)
        self.assertFalse(Order.objects.exists())

    def test_expired_intent_credits_the_verified_captured_amount(self):
        intent, _ = self.start_online_checkout(quantity=1)
        cancel_checkout_intent(intent_id=intent.pk, customer=self.customer)

        captured_amount = intent.razorpay_amount_inclusive + Decimal('25.00')
        self.assertIsNone(self.capture_amount(intent, captured_amount, 'late-capture-mismatch'))

        event = PaymentEvent.objects.get(checkout_intent=intent)
        self.assertEqual(event.amount, captured_amount)
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED)
        self.assertEqual(
            event.reconciliation_note,
            'Verified capture amount differs from the immutable checkout intent amount.',
        )
        self.assertFalse(Wallet.objects.filter(customer=self.customer).exists())
        self.assertFalse(WalletTransaction.objects.exists())
        self.assertFalse(Order.objects.filter(checkout_intent=intent).exists())

    def test_capture_replay_uses_provider_capture_identity_not_internal_event_id(self):
        intent, _ = self.start_online_checkout()
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        order = record_verified_checkout_intent_capture(
            intent_id=intent.pk, payment_attempt_id=attempt.pk,
            provider_reference='capture-replay-same-id', provider_event_id='webhook-event-id',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id, captured_currency=attempt.currency,
        )
        replay = record_verified_checkout_intent_capture(
            intent_id=intent.pk, payment_attempt_id=attempt.pk,
            provider_reference='capture-replay-same-id', provider_event_id='checkout-callback-id',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id, captured_currency=attempt.currency,
        )
        self.assertEqual(replay.pk, order.pk)
        self.assertEqual(PaymentEvent.objects.filter(provider_capture_id='capture-replay-same-id').count(), 1)
        event = PaymentEvent.objects.get(provider_capture_id='capture-replay-same-id')
        self.assertEqual(event.provider_event_id, 'webhook-event-id')

    def test_capture_boundary_rejects_wrong_provider_order_and_currency(self):
        intent, _ = self.start_online_checkout()
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        attempt.provider_order_id = 'order_provider_test_1'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        args = dict(
            intent_id=intent.pk, payment_attempt_id=attempt.pk,
            provider_reference='capture-provider-identity', provider_event_id='provider-identity-event',
            captured_amount=intent.razorpay_amount_inclusive,
        )
        with self.assertRaises(TypeError):
            record_verified_checkout_intent_capture(**args, captured_currency='INR')
        with self.assertRaises(TypeError):
            record_verified_checkout_intent_capture(**args, provider_order_id='order_provider_test_1')
        with self.assertRaises(ValidationError):
            record_verified_checkout_intent_capture(**args, provider_order_id='', captured_currency='INR')
        with self.assertRaises(ValidationError):
            record_verified_checkout_intent_capture(**args, provider_order_id='order_provider_test_1',
                                                     captured_currency='')
        with self.assertRaises(ValidationError):
            record_verified_checkout_intent_capture(**args, provider_order_id='order_wrong', captured_currency='INR')
        with self.assertRaises(ValidationError):
            record_verified_checkout_intent_capture(**args, provider_order_id='order_provider_test_1',
                                                     captured_currency='USD')
        self.assertFalse(PaymentEvent.objects.filter(provider_capture_id='capture-provider-identity').exists())
        order = record_verified_checkout_intent_capture(
            **args, provider_order_id='order_provider_test_1', captured_currency='INR',
        )
        self.assertEqual(order.checkout_intent_id, intent.pk)

    def test_expired_amount_mismatch_remains_in_reconciliation_without_credit_or_order(self):
        intent, _ = self.start_online_checkout()
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        captured = intent.razorpay_amount_inclusive + Decimal('25.00')
        self.assertIsNone(record_verified_checkout_intent_capture(
            intent_id=intent.pk, payment_attempt_id=attempt.pk,
            provider_reference='reconciliation-late-capture', provider_event_id='original-event',
            captured_amount=captured,
            provider_order_id=attempt.provider_order_id, captured_currency=attempt.currency,
        ))
        event = PaymentEvent.objects.get(provider_capture_id='reconciliation-late-capture')
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED)
        original_note = event.reconciliation_note
        cancel_checkout_intent(intent_id=intent.pk, customer=self.customer)
        self.assertIsNone(record_verified_checkout_intent_capture(
            intent_id=intent.pk, payment_attempt_id=attempt.pk,
            provider_reference='reconciliation-late-capture', provider_event_id='webhook-replay-event',
            captured_amount=captured,
            provider_order_id=attempt.provider_order_id, captured_currency=attempt.currency,
        ))
        self.assertIsNone(record_verified_checkout_intent_capture(
            intent_id=intent.pk, payment_attempt_id=attempt.pk,
            provider_reference='reconciliation-late-capture', provider_event_id='verification-replay-event',
            captured_amount=captured,
            provider_order_id=attempt.provider_order_id, captured_currency=attempt.currency,
        ))
        event.refresh_from_db()
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED)
        self.assertEqual(event.provider_event_id, 'original-event')
        self.assertEqual(event.reconciliation_note, original_note)
        self.assertFalse(Wallet.objects.filter(customer=self.customer).exists())
        self.assertFalse(WalletTransaction.objects.exists())
        self.assertFalse(Order.objects.filter(checkout_intent=intent).exists())

    def test_expired_exact_amount_capture_is_credited_once(self):
        intent, _ = self.start_online_checkout()
        cancel_checkout_intent(intent_id=intent.pk, customer=self.customer)
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        for event_id in ('late-webhook', 'late-verification-replay'):
            self.assertIsNone(record_verified_checkout_intent_capture(
                intent_id=intent.pk, payment_attempt_id=attempt.pk,
                provider_reference='exact-late-capture', provider_event_id=event_id,
                captured_amount=intent.razorpay_amount_inclusive,
                provider_order_id=attempt.provider_order_id, captured_currency=attempt.currency,
            ))
        event = PaymentEvent.objects.get(provider_capture_id='exact-late-capture')
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertEqual(event.processing_status, PaymentEvent.ProcessingStatus.WALLET_CREDITED)
        self.assertEqual(wallet.balance, intent.razorpay_amount_inclusive)
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet).count(), 1)
        self.assertFalse(Order.objects.filter(checkout_intent=intent).exists())

    def test_wallet_only_retry_resumes_fulfilment_after_first_attempt_failure(self):
        credit_wallet(
            customer=self.customer, amount=Decimal('150.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(), reference_type='test_refund', reference_id='retry-seed',
        )
        self.add_to_cart()
        key = uuid4()
        kwargs = dict(customer=self.customer, delivery_address=self.address,
                      payment_method=Order.PaymentMethod.WALLET,
                      wallet_amount_inclusive=Decimal('150.00'), idempotency_key=key)
        with patch('apps.checkout.services.fulfill_checkout_intent', side_effect=RuntimeError('simulated interruption')):
            with self.assertRaisesRegex(RuntimeError, 'simulated interruption'):
                create_order_from_cart(**kwargs)
        intent = CheckoutIntent.objects.get(idempotency_key=key)
        self.assertEqual(intent.status, CheckoutIntent.Status.ACTIVE)
        self.assertFalse(Order.objects.filter(checkout_intent=intent).exists())
        resumed = create_order_from_cart(**kwargs)
        self.assertEqual(resumed.pk, intent.pk)
        self.assertEqual(Order.objects.filter(checkout_intent=intent).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(movement_type=InventoryMovement.Type.SALE_COMMIT).count(), 1)
        self.assertEqual(WalletTransaction.objects.filter(reason=WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT).count(), 1)

    def test_checkout_intent_integer_identifier_serialization_and_routes(self):
        intent, _ = self.start_online_checkout()
        serialized = CheckoutIntentSerializer(intent).data
        self.assertEqual(serialized['id'], intent.pk)
        self.assertEqual(resolve(reverse('customer-checkout-intent-cancel', args=(intent.pk,))).kwargs['intent_id'], intent.pk)
        self.assertEqual(resolve(reverse('customer-razorpay-intent-order-create', args=(intent.pk,))).kwargs['intent_id'], intent.pk)
        self.assertEqual(resolve(reverse('customer-razorpay-intent-payment-verify', args=(intent.pk,))).kwargs['intent_id'], intent.pk)

    def test_active_wallet_hold_reduces_balance_available_to_other_debits(self):
        credit_wallet(
            customer=self.customer,
            amount=Decimal('100.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='wallet-seed',
        )
        intent, _ = self.start_online_checkout(quantity=1, wallet_amount=Decimal('80.00'))
        self.assertEqual(intent.wallet_amount_inclusive, Decimal('80.00'))
        with self.assertRaises(InsufficientWalletBalance):
            debit_wallet(
                customer=self.customer,
                amount=Decimal('30.00'),
                idempotency_key=uuid4(),
                reference_type='test_debit',
                reference_id='over-held-balance',
            )

    def test_checkout_wallet_hold_race_returns_stable_validation_and_rolls_back_new_intent(self):
        credit_wallet(
            customer=self.customer,
            amount=Decimal('150.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='wallet-hold-race-seed',
        )
        self.add_to_cart()
        client = APIClient()
        client.force_authenticate(user=self.customer)
        rejected_attempts = []
        for payment_method, wallet_amount in (
            (Order.PaymentMethod.WALLET, '150.00'),
            (Order.PaymentMethod.RAZORPAY, '50.00'),
        ):
            key = uuid4()
            payload = {
                'delivery_address_id': self.address.pk,
                'payment_method': payment_method,
                'wallet_amount_inclusive': wallet_amount,
                'idempotency_key': str(key),
            }
            with patch(
                'apps.wallet.services.hold_wallet_funds',
                side_effect=InsufficientWalletBalance('race after the balance read'),
            ):
                first = client.post(reverse('customer-order-list-create'), payload, format='json')
                replay = client.post(reverse('customer-order-list-create'), payload, format='json')

            self.assertEqual(first.status_code, 400)
            self.assertEqual(first.data['code'], 'insufficient_wallet_balance')
            self.assertEqual(first.data['errors']['wallet_amount_inclusive'], [
                'Available Wallet balance is insufficient for this checkout.'
            ])
            self.assertEqual(replay.status_code, 400)
            self.assertEqual(replay.data['code'], first.data['code'])
            self.assertEqual(replay.data['message'], first.data['message'])
            self.assertFalse(CheckoutIntent.objects.filter(idempotency_key=key).exists())
            rejected_attempts.append(key)

        self.assertFalse(Order.objects.exists())
        self.assertFalse(PaymentAttempt.objects.exists())
        self.assertFalse(WalletHold.objects.exists())
        self.assertFalse(CheckoutIntent.objects.filter(idempotency_key__in=rejected_attempts).exists())
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertEqual(wallet.balance, Decimal('150.00'))
        self.assertEqual(WalletTransaction.objects.filter(wallet=wallet).count(), 1)

    def test_wallet_hold_race_does_not_change_an_existing_active_intent_or_hold(self):
        existing_key = uuid4()
        existing_intent, _ = self.create_intent_with_key(
            existing_key,
            wallet_amount=Decimal('25.00'),
        )
        existing_hold = WalletHold.objects.get(checkout_intent=existing_intent)
        balance_before = Wallet.objects.get(customer=self.customer).balance
        new_key = uuid4()
        client = APIClient()
        client.force_authenticate(user=self.customer)

        with patch(
            'apps.wallet.services.hold_wallet_funds',
            side_effect=InsufficientWalletBalance('race on a separate new checkout'),
        ):
            response = client.post(reverse('customer-order-list-create'), {
                'delivery_address_id': self.address.pk,
                'payment_method': Order.PaymentMethod.WALLET,
                'wallet_amount_inclusive': '150.00',
                'idempotency_key': str(new_key),
            }, format='json')

        existing_intent.refresh_from_db()
        existing_hold.refresh_from_db()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'insufficient_wallet_balance')
        self.assertEqual(existing_intent.status, CheckoutIntent.Status.ACTIVE)
        self.assertEqual(existing_hold.status, WalletHold.Status.ACTIVE)
        self.assertEqual(existing_hold.amount, Decimal('25.00'))
        self.assertEqual(Wallet.objects.get(customer=self.customer).balance, balance_before)
        self.assertEqual(CheckoutIntent.objects.count(), 1)
        self.assertEqual(PaymentAttempt.objects.filter(checkout_intent=existing_intent).count(), 1)
        self.assertEqual(WalletHold.objects.count(), 1)
        self.assertFalse(CheckoutIntent.objects.filter(idempotency_key=new_key).exists())
        self.assertFalse(Order.objects.exists())

    def test_wallet_only_checkout_fulfils_without_payment_attempt(self):
        credit_wallet(
            customer=self.customer,
            amount=Decimal('150.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='wallet-only-seed',
        )
        self.add_to_cart(quantity=1)

        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.WALLET,
            wallet_amount_inclusive=Decimal('150.00'),
            idempotency_key=uuid4(),
        )

        intent.refresh_from_db()
        order = Order.objects.get(checkout_intent=intent)
        self.assertEqual(intent.status, CheckoutIntent.Status.FULFILLED)
        self.assertEqual(order.payment_method, Order.PaymentMethod.WALLET)
        self.assertFalse(PaymentAttempt.objects.filter(checkout_intent=intent).exists())
        self.assertEqual(Wallet.objects.get(customer=self.customer).balance, Decimal('0.00'))
        self.assertEqual(WalletHold.objects.get(checkout_intent=intent).status, WalletHold.Status.CONSUMED)

    def test_percentage_coupon_uses_half_even_currency_rounding(self):
        Coupon.objects.create(
            code='TENPERCENT',
            discount_type=Coupon.DiscountType.PERCENTAGE,
            discount_value=Decimal('10.00'),
        )

        discount = calculate_coupon_discount(
            code='TENPERCENT',
            discounted_product_subtotal=Decimal('10000.05'),
        )

        self.assertEqual(discount, Decimal('1000.00'))

    def test_fulfill_checkout_intent_copies_offer_snapshots_to_order_item(self):
        intent = CheckoutIntent.objects.create(
            customer=self.customer,
            delivery_address=self.address,
            customer_name_snapshot=self.address.full_name,
            customer_mobile_snapshot=self.address.phone_number,
            delivery_address_line_1_snapshot=self.address.address_line_1,
            delivery_address_line_2_snapshot=self.address.address_line_2,
            delivery_city_snapshot=self.address.city,
            delivery_state_snapshot=self.address.state,
            delivery_postal_code_snapshot=self.address.postal_code,
            delivery_country_snapshot=self.address.country,
            payment_method=CheckoutIntent.PaymentMethod.RAZORPAY,
            currency='INR',
            items_subtotal_inclusive=Decimal('90.00'),
            shipping_amount_inclusive=Decimal('50.00'),
            coupon_discount_inclusive=Decimal('0.00'),
            wallet_amount_inclusive=Decimal('0.00'),
            razorpay_amount_inclusive=Decimal('140.00'),
            idempotency_key=uuid4(),
        )
        CheckoutIntentItem.objects.create(
            intent=intent,
            product=self.product,
            product_name_snapshot=self.product.name,
            original_unit_price_inclusive=Decimal('100.00'),
            discount_percentage_snapshot=Decimal('0.00'),
            offer_discount_inclusive_snapshot=Decimal('10.00'),
            offer_id_snapshot=42,
            offer_name_snapshot='Festive Offer',
            unit_price_inclusive=Decimal('90.00'),
            quantity=1,
            line_total_inclusive=Decimal('90.00'),
        )
        PaymentAttempt.objects.create(
            checkout_intent=intent,
            attempt_number=1,
            provider_order_id='order_offer_snapshot_1',
            amount=Decimal('140.00'),
            currency='INR',
            idempotency_key=uuid4(),
        )

        order = self.capture(intent, provider_reference='capture-offer-snapshot-1')

        order_item = OrderItem.objects.get(order=order)
        self.assertEqual(order_item.offer_discount_inclusive_snapshot, Decimal('10.00'))
        self.assertEqual(order_item.offer_id_snapshot, 42)
        self.assertEqual(order_item.offer_name_snapshot, 'Festive Offer')

    def test_online_intent_locks_offer_snapshots_razorpay_amount_and_survives_offer_changes(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.offers.models import Offer
        from apps.payments.razorpay_services import create_razorpay_order_for_intent

        now = timezone.now()
        self.product.price = Decimal('6000.00')
        self.product.discount_percentage = Decimal('10.00')
        self.product.save(update_fields=['price', 'discount_percentage'])
        offer = Offer.objects.create(
            name='Online Sofa Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(self.product)
        Coupon.objects.create(
            code='TENOFF',
            discount_type=Coupon.DiscountType.PERCENTAGE,
            discount_value=Decimal('10.00'),
        )
        credit_wallet(
            customer=self.customer,
            amount=Decimal('1000.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='online-offer-wallet-seed',
        )
        self.add_to_cart(quantity=2)

        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            coupon_code='TENOFF',
            wallet_amount_inclusive=Decimal('500.00'),
            idempotency_key=uuid4(),
        )
        # 2 * (6000 - 10% = 5400 - 300 offer = 5100) = 10200; - 1020 coupon + 50 ship - 500 wallet = 8730
        self.assertEqual(intent.items_subtotal_inclusive, Decimal('10200.00'))
        self.assertEqual(intent.coupon_discount_inclusive, Decimal('1020.00'))
        self.assertEqual(intent.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(intent.wallet_amount_inclusive, Decimal('500.00'))
        self.assertEqual(intent.razorpay_amount_inclusive, Decimal('8730.00'))

        intent_item = CheckoutIntentItem.objects.get(intent=intent)
        self.assertEqual(intent_item.original_unit_price_inclusive, Decimal('6000.00'))
        self.assertEqual(intent_item.discount_percentage_snapshot, Decimal('10.00'))
        self.assertEqual(intent_item.offer_id_snapshot, offer.pk)
        self.assertEqual(intent_item.offer_name_snapshot, 'Online Sofa Offer')
        self.assertEqual(intent_item.offer_discount_inclusive_snapshot, Decimal('600.00'))
        self.assertEqual(intent_item.unit_price_inclusive, Decimal('5100.00'))
        self.assertEqual(intent_item.line_total_inclusive, Decimal('10200.00'))

        # Mutate, deactivate, and expire the live Offer before provider order creation & capture.
        offer.name = 'Mutated Offer'
        offer.discount_value = Decimal('999.00')
        offer.is_active = False
        offer.starts_at = now - timedelta(days=5)
        offer.ends_at = now - timedelta(days=2)
        offer.save()

        recorded = {}

        def fake_create_order(amount_paise, currency, receipt):
            recorded['amount_paise'] = amount_paise
            recorded['currency'] = currency
            recorded['receipt'] = receipt
            return {
                'id': 'order_offer_locked_1',
                'amount': amount_paise,
                'currency': currency,
                'receipt': receipt,
            }

        with (
            patch(
                'apps.payments.razorpay_services.get_razorpay_config',
                return_value=SimpleNamespace(key_id='rzp_test_key', key_secret='secret'),
            ),
            patch(
                'apps.payments.razorpay_provider.RazorpayClient.create_order',
                side_effect=fake_create_order,
            ),
        ):
            payload = create_razorpay_order_for_intent(intent_id=intent.pk, customer=self.customer)

        self.assertEqual(recorded['amount_paise'], 873000)
        self.assertEqual(payload['amount'], 873000)

        order = self.capture(intent, provider_reference='capture-online-offer-1')
        order_item = OrderItem.objects.get(order=order)
        self.assertEqual(order.items_subtotal_inclusive, Decimal('10200.00'))
        self.assertEqual(order.coupon_discount_inclusive, Decimal('1020.00'))
        self.assertEqual(order.wallet_amount_inclusive, Decimal('500.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('8730.00'))
        self.assertEqual(order_item.offer_id_snapshot, offer.pk)
        self.assertEqual(order_item.offer_name_snapshot, 'Online Sofa Offer')
        self.assertEqual(order_item.offer_discount_inclusive_snapshot, Decimal('600.00'))
        self.assertEqual(order_item.unit_price_inclusive, Decimal('5100.00'))
        self.assertEqual(order_item.line_total_inclusive, Decimal('10200.00'))

    def test_wallet_only_checkout_applies_product_offer_coupon_and_shipping_once(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.offers.models import Offer

        now = timezone.now()
        self.product.price = Decimal('6000.00')
        self.product.discount_percentage = Decimal('10.00')
        self.product.save(update_fields=['price', 'discount_percentage'])
        offer = Offer.objects.create(
            name='Wallet Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('200.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(self.product)
        Coupon.objects.create(
            code='SAVE300',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
        )
        credit_wallet(
            customer=self.customer,
            amount=Decimal('5000.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='wallet-only-offer-seed',
        )
        self.add_to_cart(quantity=1)

        # (6000 - 10% = 5400 - 200 offer = 5200) - 300 coupon + 50 shipping = 4950
        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.WALLET,
            coupon_code='SAVE300',
            wallet_amount_inclusive=Decimal('4950.00'),
            idempotency_key=uuid4(),
        )
        self.assertEqual(intent.status, CheckoutIntent.Status.FULFILLED)
        order = Order.objects.get(checkout_intent=intent)
        order_item = OrderItem.objects.get(order=order)
        self.assertEqual(order.items_subtotal_inclusive, Decimal('5200.00'))
        self.assertEqual(order.coupon_discount_inclusive, Decimal('300.00'))
        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.wallet_amount_inclusive, Decimal('4950.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('0.00'))
        self.assertEqual(order_item.offer_id_snapshot, offer.pk)
        self.assertEqual(order_item.offer_discount_inclusive_snapshot, Decimal('200.00'))
        self.assertEqual(order_item.unit_price_inclusive, Decimal('5200.00'))
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertEqual(wallet.balance, Decimal('50.00'))


class CheckoutAttemptRecoveryAPITests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='recovery-customer',
            email='recovery-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='recovery-other-customer',
            email='recovery-other@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='recovery-admin',
            email='recovery-admin@example.com',
            password='SecurePassword123!',
            role='admin',
            is_staff=True,
        )
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Recovery Recipient',
            phone_number='9876543210',
            address_line_1='10 Recovery Lane',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        self.category = Category.objects.create(name='Recovery Category')
        self.product = Product.objects.create(
            name='Recovery Desk',
            price=Decimal('100.00'),
            category=self.category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.cart = Cart.objects.create(customer=self.customer)
        self.client = APIClient()

    def status_url(self, key):
        return reverse('customer-checkout-attempt-status', kwargs={'idempotency_key': key})

    def create_razorpay_intent(self, key=None, *, wallet_amount=Decimal('0.00'), quantity=1):
        if wallet_amount > 0:
            credit_wallet(
                customer=self.customer,
                amount=Decimal('200.00'),
                reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
                idempotency_key=uuid4(),
                reference_type='test_refund',
                reference_id=f'recovery-seed-{uuid4()}',
            )
        CartItem.objects.create(cart=self.cart, product=self.product, quantity=quantity)
        key = key or uuid4()
        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            wallet_amount_inclusive=wallet_amount,
            idempotency_key=key,
        )
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        attempt.provider_order_id = f'order_rec_{intent.pk}'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        return intent, attempt, key

    def create_operation(self, attempt, status_value):
        from apps.payments.models import PaymentProviderOperation

        op = PaymentProviderOperation.objects.create(
            operation_type=PaymentProviderOperation.Type.CREATE_ORDER,
            payment_attempt=attempt,
            request_fingerprint='a' * 64,
        )
        if status_value != PaymentProviderOperation.Status.PENDING:
            PaymentProviderOperation._base_manager.filter(pk=op.pk).update(
                status=status_value,
                provider_reference_id=attempt.provider_order_id or 'order_ref_test'
                if status_value == PaymentProviderOperation.Status.SUCCEEDED
                else '',
            )
            op.refresh_from_db()
        return op

    def capture_intent(self, intent, attempt, ref=None):
        ref = ref or f'pay_rec_{uuid4().hex[:12]}'
        return record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference=ref,
            provider_event_id=f'evt_{ref}',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency='INR',
        )

    def db_counts(self):
        from apps.payments.models import PaymentProviderOperation, RazorpayWebhookEvent

        return {
            'orders': Order.objects.count(),
            'intents': CheckoutIntent.objects.count(),
            'attempts': PaymentAttempt.objects.count(),
            'events': PaymentEvent.objects.count(),
            'webhooks': RazorpayWebhookEvent.objects.count(),
            'ops': PaymentProviderOperation.objects.count(),
            'holds': WalletHold.objects.count(),
            'txns': WalletTransaction.objects.count(),
            'movements': InventoryMovement.objects.count(),
        }

    def test_auth_and_customer_isolation(self):
        intent, _, key = self.create_razorpay_intent()

        unauth = self.client.get(self.status_url(key))
        self.assertEqual(unauth.status_code, 401)

        self.client.force_authenticate(user=self.admin)
        admin_res = self.client.get(self.status_url(key))
        self.assertEqual(admin_res.status_code, 403)

        self.client.force_authenticate(user=self.other_customer)
        other_res = self.client.get(self.status_url(key))
        self.assertEqual(other_res.status_code, 200)
        self.assertTrue(other_res.data['success'])
        self.assertEqual(other_res.data['state'], 'not_found')
        self.assertNotIn('intent', other_res.data)
        self.assertNotIn('order', other_res.data)

        self.client.force_authenticate(user=self.customer)
        before = self.db_counts()
        owner_res = self.client.get(self.status_url(key))
        self.assertEqual(owner_res.status_code, 200)
        self.assertEqual(owner_res.data['state'], 'active_intent')
        self.assertEqual(owner_res.data['intent']['id'], intent.pk)
        self.assertEqual(self.db_counts(), before)

    def test_not_found_and_active_intent_operation_statuses(self):
        from apps.payments.models import PaymentProviderOperation

        self.client.force_authenticate(user=self.customer)
        missing_res = self.client.get(self.status_url(uuid4()))
        self.assertEqual(missing_res.status_code, 200)
        self.assertEqual(missing_res.data['state'], 'not_found')

        for safe_status in (
            PaymentProviderOperation.Status.PENDING,
            PaymentProviderOperation.Status.FAILED,
            PaymentProviderOperation.Status.SUCCEEDED,
        ):
            CartItem.objects.filter(cart=self.cart).delete()
            intent, attempt, key = self.create_razorpay_intent()
            self.create_operation(attempt, safe_status)
            res = self.client.get(self.status_url(key))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data['state'], 'active_intent', msg=safe_status)
            self.assertEqual(res.data['intent']['status'], 'active')
            self.assertEqual(
                set(res.data['intent'].keys()),
                set(CheckoutIntentSerializer(intent).data.keys()),
            )

        for blocked_status in (
            PaymentProviderOperation.Status.SUBMITTING,
            PaymentProviderOperation.Status.UNKNOWN,
            PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
        ):
            CartItem.objects.filter(cart=self.cart).delete()
            intent, attempt, key = self.create_razorpay_intent()
            self.create_operation(attempt, blocked_status)
            res = self.client.get(self.status_url(key))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data['state'], 'reconciliation_required', msg=blocked_status)
            self.assertEqual(res.data['disposition'], 'reconciliation_required')

    def test_order_created_for_fulfilled_intent_and_cod_with_wallet(self):
        self.client.force_authenticate(user=self.customer)

        intent, attempt, rz_key = self.create_razorpay_intent()
        order = self.capture_intent(intent, attempt)
        res = self.client.get(self.status_url(rz_key))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['state'], 'order_created')
        self.assertEqual(res.data['order']['id'], order.pk)
        self.assertEqual(res.data['intent']['id'], intent.pk)

        credit_wallet(
            customer=self.customer,
            amount=Decimal('100.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='cod-wallet-recovery-seed',
        )
        CartItem.objects.filter(cart=self.cart).delete()
        CartItem.objects.create(cart=self.cart, product=self.product, quantity=1)
        cod_key = uuid4()
        cod_order = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.COD,
            wallet_amount_inclusive=Decimal('25.00'),
            idempotency_key=cod_key,
            cart_snapshot=[{'product_id': self.product.pk, 'quantity': 1}],
        )
        cod_res = self.client.get(self.status_url(cod_key))
        self.assertEqual(cod_res.status_code, 200)
        self.assertEqual(cod_res.data['state'], 'order_created')
        self.assertEqual(cod_res.data['order']['id'], cod_order.pk)

    def test_expired_stock_unavailable_and_wallet_credited_states(self):
        from django.utils import timezone

        self.client.force_authenticate(user=self.customer)

        expired_intent, _, expired_key = self.create_razorpay_intent(wallet_amount=Decimal('20.00'))
        cancel_checkout_intent(intent_id=expired_intent.pk, customer=self.customer)
        expired_res = self.client.get(self.status_url(expired_key))
        self.assertEqual(expired_res.status_code, 200)
        self.assertEqual(expired_res.data['state'], 'expired')
        self.assertEqual(expired_res.data['intent']['status'], 'expired')

        CartItem.objects.filter(cart=self.cart).delete()
        credited_intent, credited_attempt, credited_key = self.create_razorpay_intent()
        cancel_checkout_intent(intent_id=credited_intent.pk, customer=self.customer)
        self.capture_intent(credited_intent, credited_attempt, ref='pay_late_cap_1')
        credited_res = self.client.get(self.status_url(credited_key))
        self.assertEqual(credited_res.status_code, 200)
        self.assertEqual(credited_res.data['state'], 'wallet_credited')
        self.assertEqual(credited_res.data['disposition'], 'wallet_credited')
        self.assertEqual(credited_res.data['credited_amount_inclusive'], '150.00')

        CartItem.objects.filter(cart=self.cart).delete()
        stock_intent, _, stock_key = self.create_razorpay_intent()
        CheckoutIntent._base_manager.filter(pk=stock_intent.pk).update(
            status=CheckoutIntent.Status.STOCK_UNAVAILABLE,
            resolved_at=timezone.now(),
        )
        stock_res = self.client.get(self.status_url(stock_key))
        self.assertEqual(stock_res.status_code, 200)
        self.assertEqual(stock_res.data['state'], 'stock_unavailable')

    def test_unlinked_webhook_by_provider_order_id_requires_reconciliation(self):
        from apps.payments.models import RazorpayWebhookEvent

        self.client.force_authenticate(user=self.customer)
        intent, attempt, key = self.create_razorpay_intent()
        RazorpayWebhookEvent.objects.create(
            provider_event_id='evt_unlinked_1',
            event_type='payment.captured',
            provider_payment_id='pay_unlinked_1',
            provider_order_id=attempt.provider_order_id,
            amount_paise=15000,
            currency='INR',
            payload_fingerprint='b' * 64,
            status=RazorpayWebhookEvent.Status.RECEIVED,
            checkout_intent=None,
            attempt=None,
        )
        res = self.client.get(self.status_url(key))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['state'], 'reconciliation_required')
        self.assertEqual(res.data['intent']['id'], intent.pk)

    def test_unrecorded_authorized_or_captured_retry_attempt_blocks_active_and_wallet_credited(self):
        self.client.force_authenticate(user=self.customer)

        for status_value in (PaymentAttempt.Status.AUTHORIZED, PaymentAttempt.Status.CAPTURED):
            CartItem.objects.filter(cart=self.cart).delete()
            intent, _, key = self.create_razorpay_intent()
            PaymentAttempt.objects.create(
                checkout_intent=intent,
                attempt_number=2,
                provider_order_id=f'order_retry_{uuid4().hex[:8]}',
                amount=intent.razorpay_amount_inclusive,
                currency='INR',
                status=status_value,
                idempotency_key=uuid4(),
            )
            res = self.client.get(self.status_url(key))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data['state'], 'reconciliation_required', msg=status_value)

        CartItem.objects.filter(cart=self.cart).delete()
        credited_intent, credited_attempt, credited_key = self.create_razorpay_intent()
        cancel_checkout_intent(intent_id=credited_intent.pk, customer=self.customer)
        self.capture_intent(credited_intent, credited_attempt, ref='pay_late_cap_2')
        PaymentAttempt.objects.create(
            checkout_intent=credited_intent,
            attempt_number=2,
            provider_order_id='order_retry_unrecorded_cap',
            amount=credited_intent.razorpay_amount_inclusive,
            currency='INR',
            status=PaymentAttempt.Status.CAPTURED,
            idempotency_key=uuid4(),
        )
        credited_res = self.client.get(self.status_url(credited_key))
        self.assertEqual(credited_res.status_code, 200)
        self.assertEqual(credited_res.data['state'], 'reconciliation_required')

    def test_active_wallet_hold_on_terminal_states_and_orphan_evidence_require_reconciliation(self):
        from django.utils import timezone

        self.client.force_authenticate(user=self.customer)

        # Active WalletHold on EXPIRED, STOCK_UNAVAILABLE, and WALLET_CREDITED intents.
        for terminal_status in (
            CheckoutIntent.Status.EXPIRED,
            CheckoutIntent.Status.STOCK_UNAVAILABLE,
        ):
            CartItem.objects.filter(cart=self.cart).delete()
            intent, _, key = self.create_razorpay_intent(wallet_amount=Decimal('20.00'))
            CheckoutIntent._base_manager.filter(pk=intent.pk).update(
                status=terminal_status,
                resolved_at=timezone.now(),
            )
            res = self.client.get(self.status_url(key))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.data['state'], 'reconciliation_required', msg=terminal_status)

        CartItem.objects.filter(cart=self.cart).delete()
        wc_intent, wc_attempt, wc_key = self.create_razorpay_intent(wallet_amount=Decimal('20.00'))
        hold = WalletHold.objects.get(checkout_intent=wc_intent)
        CheckoutIntent._base_manager.filter(pk=wc_intent.pk).update(
            status=CheckoutIntent.Status.EXPIRED,
            resolved_at=timezone.now(),
        )
        # Keep the WalletHold artificially ACTIVE while the capture is wallet-credited.
        PaymentAttempt.objects.filter(pk=wc_attempt.pk).update(status=PaymentAttempt.Status.CAPTURED)
        capture = PaymentEvent.objects.create(
            checkout_intent=wc_intent,
            attempt=wc_attempt,
            provider='razorpay',
            provider_event_id='evt_wc_hold_active',
            provider_capture_id='pay_wc_hold_active',
            amount=wc_intent.razorpay_amount_inclusive,
            currency='INR',
            captured_at=timezone.now(),
            processing_status=PaymentEvent.ProcessingStatus.WALLET_CREDITED,
        )
        from uuid import NAMESPACE_URL, uuid5

        credit_wallet(
            customer=self.customer,
            amount=capture.amount,
            reason=WalletTransaction.Reason.EXPIRED_INTENT_LATE_CAPTURE,
            idempotency_key=uuid5(
                NAMESPACE_URL,
                f'idl-stock-shortage-wallet:razorpay:{capture.provider_capture_id}',
            ),
            reference_type='payment_capture',
            reference_id=capture.provider_capture_id,
        )
        self.assertEqual(WalletHold.objects.get(pk=hold.pk).status, WalletHold.Status.ACTIVE)
        wc_res = self.client.get(self.status_url(wc_key))
        self.assertEqual(wc_res.status_code, 200)
        self.assertEqual(wc_res.data['state'], 'reconciliation_required')

        # Inconsistent FULFILLED intent with no linked Order.
        CartItem.objects.filter(cart=self.cart).delete()
        fulfilled_intent, _, fulfilled_key = self.create_razorpay_intent()
        CheckoutIntent._base_manager.filter(pk=fulfilled_intent.pk).update(
            status=CheckoutIntent.Status.FULFILLED,
            resolved_at=timezone.now(),
        )
        fulfilled_res = self.client.get(self.status_url(fulfilled_key))
        self.assertEqual(fulfilled_res.status_code, 200)
        self.assertEqual(fulfilled_res.data['state'], 'reconciliation_required')

        # Orphan WalletTransaction matching the idempotency key directly.
        orphan_key = uuid4()
        credit_wallet(
            customer=self.customer,
            amount=Decimal('10.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=orphan_key,
            reference_type='orphan_test',
            reference_id='orphan-1',
        )
        orphan_res = self.client.get(self.status_url(orphan_key))
        self.assertEqual(orphan_res.status_code, 200)
        self.assertEqual(orphan_res.data['state'], 'reconciliation_required')
