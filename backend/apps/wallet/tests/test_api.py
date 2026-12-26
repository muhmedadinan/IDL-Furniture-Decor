import json
import uuid
from decimal import Decimal

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.auth.models import User
from apps.checkout.models import CheckoutIntent
from apps.wallet.models import Wallet, WalletHold, WalletTransaction
from apps.wallet.services import credit_wallet, hold_wallet_funds, release_wallet_hold


class CustomerWalletAPITests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            email='wallet-api-customer@example.test',
            username='wallet-api-customer',
            password='not-a-real-secret',
        )
        self.other_customer = User.objects.create_user(
            email='wallet-api-other@example.test',
            username='wallet-api-other',
            password='not-a-real-secret',
        )
        self.summary_url = reverse('customer-wallet-summary')
        self.transactions_url = reverse('customer-wallet-transactions')

    def authenticate(self, customer=None):
        self.client.force_authenticate(user=customer or self.customer)

    def credit(self, customer, amount='100.00', reason=WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND):
        return credit_wallet(
            customer=customer,
            amount=Decimal(amount),
            reason=reason,
            idempotency_key=uuid.uuid4(),
            reference_type='test_credit',
            reference_id=str(uuid.uuid4()),
        )

    def create_active_hold(self, customer, amount='25.00'):
        intent = CheckoutIntent.objects.create(
            customer=customer,
            customer_name_snapshot='Wallet Customer',
            customer_mobile_snapshot='9000000000',
            delivery_address_line_1_snapshot='1 Example Street',
            delivery_address_line_2_snapshot='',
            delivery_city_snapshot='Kochi',
            delivery_state_snapshot='Kerala',
            delivery_postal_code_snapshot='682001',
            delivery_country_snapshot='India',
            payment_method=CheckoutIntent.PaymentMethod.WALLET,
            items_subtotal_inclusive=Decimal(amount),
            coupon_discount_inclusive=Decimal('0.00'),
            shipping_amount_inclusive=Decimal('0.00'),
            wallet_amount_inclusive=Decimal(amount),
            razorpay_amount_inclusive=Decimal('0.00'),
            idempotency_key=uuid.uuid4(),
        )
        return hold_wallet_funds(
            customer=customer,
            amount=Decimal(amount),
            checkout_intent=intent,
            idempotency_key=uuid.uuid4(),
        )

    def test_customer_reads_own_wallet_balance(self):
        self.credit(self.customer, '250.00')
        self.authenticate()

        response = self.client.get(self.summary_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['wallet'], {
            'balance': '250.00',
            'available_balance': '250.00',
            'currency': 'INR',
        })
        self.assertEqual(json.loads(response.content)['wallet'], {
            'balance': '250.00',
            'available_balance': '250.00',
            'currency': 'INR',
        })

    def test_customer_cannot_read_another_customers_wallet(self):
        self.credit(self.other_customer, '900.00')
        self.authenticate(self.customer)

        response = self.client.get(self.summary_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['wallet']['balance'], '0.00')
        self.assertFalse(Wallet.objects.filter(customer=self.customer).exists())

    def test_missing_wallet_returns_zero_without_creating_wallet(self):
        self.authenticate()

        response = self.client.get(self.summary_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['wallet'], {
            'balance': '0.00',
            'available_balance': '0.00',
            'currency': 'INR',
        })
        self.assertEqual(json.loads(response.content)['wallet'], {
            'balance': '0.00',
            'available_balance': '0.00',
            'currency': 'INR',
        })
        self.assertFalse(Wallet.objects.filter(customer=self.customer).exists())

    def test_available_balance_subtracts_only_active_wallet_holds(self):
        self.credit(self.customer, '250.00')
        self.create_active_hold(self.customer, '70.00')
        self.authenticate()

        response = self.client.get(self.summary_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['wallet']['balance'], '250.00')
        self.assertEqual(response.data['wallet']['available_balance'], '180.00')
        self.assertEqual(json.loads(response.content)['wallet']['available_balance'], '180.00')
        self.assertEqual(WalletHold.objects.filter(wallet__customer=self.customer).count(), 1)

    def test_released_hold_does_not_reduce_available_balance(self):
        self.credit(self.customer, '250.00')
        hold = self.create_active_hold(self.customer, '70.00')
        release_wallet_hold(hold_id=hold.pk, customer=self.customer)
        self.authenticate()

        response = self.client.get(self.summary_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['wallet']['available_balance'], '250.00')

    def test_transaction_history_is_newest_first_and_uses_customer_safe_reason_labels(self):
        older = self.credit(
            self.customer,
            '100.00',
            WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
        )
        newer = self.credit(
            self.customer,
            '50.00',
            WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
        )
        self.authenticate()

        response = self.client.get(self.transactions_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['transactions']], [newer.pk, older.pk])
        self.assertEqual(
            response.data['transactions'][0]['reason_label'],
            'Refund: eligible order cancellation',
        )
        self.assertEqual(
            set(response.data['transactions'][0]),
            {'id', 'entry_type', 'amount', 'currency', 'reason', 'reason_label', 'balance_after', 'created_at'},
        )
        self.assertEqual(response.data['transactions'][0]['reason'], 'pre_shipment_cancellation_auto_refund')

    def test_transaction_history_is_limited_to_authenticated_customer(self):
        own = self.credit(self.customer, '25.00')
        self.credit(self.other_customer, '900.00')
        self.authenticate()

        response = self.client.get(self.transactions_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['transactions']], [own.pk])
        self.assertEqual(response.data['count'], 1)

    def test_empty_transaction_history_returns_valid_empty_page(self):
        self.authenticate()

        response = self.client.get(self.transactions_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 0)
        self.assertEqual(response.data['transactions'], [])
        self.assertIsNone(response.data['next'])
        self.assertIsNone(response.data['previous'])

    def test_transaction_history_supports_page_size_pagination(self):
        entries = [self.credit(self.customer, '1.00') for _ in range(23)]
        self.authenticate()

        response = self.client.get(self.transactions_url, {'page': 2, 'page_size': 5})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 23)
        self.assertEqual(response.data['page'], 2)
        self.assertEqual(response.data['page_size'], 5)
        self.assertEqual(response.data['total_pages'], 5)
        self.assertEqual(len(response.data['transactions']), 5)
        self.assertIsNotNone(response.data['next'])
        self.assertIsNotNone(response.data['previous'])
        self.assertNotIn(entries[-1].pk, [row['id'] for row in response.data['transactions']])

    def test_wallet_endpoints_reject_unauthenticated_requests(self):
        summary = self.client.get(self.summary_url)
        transactions = self.client.get(self.transactions_url)

        self.assertEqual(summary.status_code, 401)
        self.assertEqual(transactions.status_code, 401)

    def test_wallet_endpoints_reject_non_customer_accounts(self):
        admin = User.objects.create_user(
            email='wallet-api-admin@example.test',
            username='wallet-api-admin',
            password='not-a-real-secret',
            role='admin',
        )
        self.authenticate(admin)

        summary = self.client.get(self.summary_url)
        transactions = self.client.get(self.transactions_url)

        self.assertEqual(summary.status_code, 403)
        self.assertEqual(transactions.status_code, 403)
