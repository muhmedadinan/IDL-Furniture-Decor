from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.addresses.models import Address
from apps.auth.models import User
from apps.category.models import Category
from apps.products.models import Product
from apps.inventory.models import InventoryMovement
from apps.orders.models import CommerceConfiguration, Order
from apps.payments.models import PaymentAttempt, PaymentEvent, Refund
from apps.payments.razorpay_provider import RazorpayTransportError
from apps.payments.tests.helpers import create_legacy_pending_order


TEST_SETTINGS = {
    'RAZORPAY_MODE': 'test',
    'RAZORPAY_KEY_ID': 'rzp_test_recovery',
    'RAZORPAY_KEY_SECRET': 'test-secret-not-used-for-network',
}


@override_settings(**TEST_SETTINGS)
class RazorpayLateCaptureRecoveryCommandTests(TestCase):
    payment_id = 'pay_recovery_001'
    provider_order_id = 'order_recovery_001'

    def setUp(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        customer = User.objects.create_user(
            username='recovery-customer',
            email='recovery-customer@example.test',
            password='CustomerPassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Recovery Buyer',
            phone_number='9876543210',
            address_line_1='1 Recovery Street',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        category = Category.objects.create(name='Recovery Test Category')
        self.product = Product.objects.create(
            name='Recovery Test Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        self.order = create_legacy_pending_order(
            customer=customer, address=address, product=self.product,
            shipping=Decimal('50.00'),
        )
        self.attempt = self.order.payment_attempts.get()
        self.attempt.provider_order_id = self.provider_order_id
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        self.payment = self.provider_payment()
        self.output = StringIO()

    def provider_payment(self, **overrides):
        payment = {
            'id': self.payment_id,
            'order_id': self.provider_order_id,
            'status': 'captured',
            'amount': 15000,
            'currency': 'INR',
            'created_at': int(timezone.now().timestamp()),
        }
        payment.update(overrides)
        return payment

    def run_command(self, *, confirm=False, dry_run=False, payment_id=None):
        options = [
            '--order-number', str(self.order.order_number),
            '--payment-id', payment_id or self.payment_id,
        ]
        if confirm:
            options.append('--confirm')
        if dry_run:
            options.append('--dry-run')
        return call_command(
            'recover_razorpay_late_capture', *options, stdout=self.output,
        )

    def assert_unchanged(self):
        self.order.refresh_from_db()
        self.attempt.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(self.attempt.status, PaymentAttempt.Status.PENDING)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertFalse(PaymentEvent.objects.filter(order=self.order).exists())
        self.assertFalse(Refund.objects.filter(order=self.order).exists())

    @patch('apps.payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment')
    def test_verified_legacy_capture_commits_stock_without_a_reservation(self, fetch):
        fetch.return_value = self.payment

        self.run_command(confirm=True)

        self.order.refresh_from_db()
        self.attempt.refresh_from_db()
        self.product.refresh_from_db()
        capture = PaymentEvent.objects.get(order=self.order, provider_capture_id=self.payment_id)
        self.assertIn('Capture reconciled: committed', self.output.getvalue())
        self.assertEqual(capture.processing_status, PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED)
        self.assertEqual(capture.provider_event_id, f'late-reconciliation-{self.payment_id}')
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.attempt.status, PaymentAttempt.Status.CAPTURED)
        self.assertEqual(self.product.stock_quantity, 4)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=self.order,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), 1)
        self.assertFalse(Refund.objects.filter(order=self.order).exists())

    @patch('apps.payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment')
    def test_dry_run_verifies_provider_without_database_changes(self, fetch):
        fetch.return_value = self.payment
        self.run_command(dry_run=True)
        self.assertIn('DRY RUN', self.output.getvalue())
        fetch.assert_called_once_with(self.payment_id)
        self.assert_unchanged()

    def test_missing_confirm_flag_defaults_to_dry_run(self):
        with patch(
            'apps.payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=self.payment,
        ) as fetch:
            self.run_command()
        self.assertIn('DRY RUN', self.output.getvalue())
        fetch.assert_called_once_with(self.payment_id)
        self.assert_unchanged()

    def assert_provider_rejection(self, provider_payment, expected_message):
        with patch(
            'apps.payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=provider_payment,
        ) as fetch:
            with self.assertRaisesMessage(CommandError, expected_message):
                self.run_command(confirm=True)
        fetch.assert_called_once_with(self.payment_id)
        self.assert_unchanged()

    def test_wrong_payment_id_is_rejected(self):
        self.assert_provider_rejection(
            self.provider_payment(id='pay_different'),
            'does not report a valid captured INR payment',
        )

    def test_wrong_provider_order_id_is_rejected(self):
        self.assert_provider_rejection(
            self.provider_payment(order_id='order_different'),
            'No matching Order payment attempt was found',
        )

    def test_amount_mismatch_is_rejected(self):
        self.assert_provider_rejection(self.provider_payment(amount=14999), 'Provider amount does not match')

    def test_currency_mismatch_is_rejected(self):
        self.assert_provider_rejection(
            self.provider_payment(currency='USD'),
            'does not report a valid captured INR payment',
        )

    def test_payment_not_captured_is_rejected(self):
        self.assert_provider_rejection(
            self.provider_payment(status='authorized'),
            'does not report a valid captured INR payment',
        )

    def test_existing_capture_is_not_recorded_twice(self):
        with patch(
            'apps.payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=self.payment,
        ):
            self.run_command(confirm=True)
            self.output = StringIO()
            self.run_command(confirm=True)
        self.assertIn('Capture already reconciled', self.output.getvalue())
        self.assertEqual(PaymentEvent.objects.filter(order=self.order).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=self.order,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).count(), 1)

    def test_provider_api_failure_leaves_database_unchanged(self):
        with patch(
            'apps.payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            side_effect=RazorpayTransportError,
        ):
            with self.assertRaisesMessage(CommandError, 'could not be independently verified'):
                self.run_command(confirm=True)
        self.assert_unchanged()

