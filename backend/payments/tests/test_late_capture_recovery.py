from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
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
from payments.razorpay_provider import RazorpayTransportError
from payments.razorpay_services import RazorpayUnavailable
from orders.services import create_order_from_cart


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
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)
        self.order = create_order_from_cart(
            customer=customer,
            delivery_address=address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )
        self.attempt = self.order.payment_attempts.get()
        self.attempt.provider_order_id = self.provider_order_id
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        self.reservation = self.order.items.get().inventory_reservation
        self.expire_reservation()
        self.payment = self.provider_payment()
        self.output = StringIO()

    def expire_reservation(self):
        expired_at = timezone.now() - timedelta(minutes=1)
        InventoryReservation._base_manager.filter(pk=self.reservation.pk).update(
            created_at=expired_at - timedelta(minutes=15),
            expires_at=expired_at,
        )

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
        self.reservation.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(self.attempt.status, PaymentAttempt.Status.PENDING)
        self.assertEqual(self.reservation.status, InventoryReservation.Status.ACTIVE)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 1)
        self.assertFalse(PaymentEvent.objects.filter(order=self.order).exists())
        self.assertFalse(Refund.objects.filter(order=self.order).exists())

    @patch('payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund')
    @patch('payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment')
    def test_verified_late_capture_records_and_submits_refund(self, fetch, submit):
        fetch.return_value = self.payment
        submit.side_effect = lambda refund_id: Refund.objects.get(pk=refund_id)

        self.run_command(confirm=True)

        fetch.assert_called_once_with(self.payment_id)
        submit.assert_called_once()
        self.order.refresh_from_db()
        self.attempt.refresh_from_db()
        self.reservation.refresh_from_db()
        self.product.refresh_from_db()
        capture = PaymentEvent.objects.get(order=self.order, provider_capture_id=self.payment_id)
        refund = Refund.objects.get(payment_event=capture)
        self.assertEqual(capture.processing_status, PaymentEvent.ProcessingStatus.REFUND_PENDING)
        self.assertEqual(capture.provider_event_id, f'late-recovery-{self.payment_id}')
        self.assertEqual(refund.reason_code, Refund.ReasonCode.LATE_CAPTURE)
        self.assertEqual(refund.amount, Decimal('150.00'))
        self.assertEqual(refund.status, Refund.Status.REQUESTED)
        self.assertEqual(self.order.status, Order.Status.EXPIRED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(self.attempt.status, PaymentAttempt.Status.CAPTURED)
        self.assertEqual(self.reservation.status, InventoryReservation.Status.EXPIRED)
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertFalse(InventoryMovement.objects.filter(
            reservation=self.reservation,
            movement_type=InventoryMovement.Type.RESERVATION_COMMIT,
        ).exists())

    @patch('payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund')
    @patch('payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment')
    def test_dry_run_verifies_provider_without_database_or_refund_changes(self, fetch, submit):
        fetch.return_value = self.payment

        self.run_command(dry_run=True)

        self.assertIn('DRY RUN', self.output.getvalue())
        fetch.assert_called_once_with(self.payment_id)
        submit.assert_not_called()
        self.assert_unchanged()

    def test_missing_confirm_flag_defaults_to_dry_run(self):
        with patch(
            'payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=self.payment,
        ), patch('payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund') as submit:
            self.run_command()
        self.assertIn('DRY RUN', self.output.getvalue())
        submit.assert_not_called()
        self.assert_unchanged()

    def assert_provider_rejection(self, provider_payment, expected_message):
        with patch(
            'payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=provider_payment,
        ), patch('payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund') as submit:
            with self.assertRaisesMessage(CommandError, expected_message):
                self.run_command(confirm=True)
        submit.assert_not_called()
        self.assert_unchanged()

    def test_wrong_payment_id_is_rejected(self):
        self.assert_provider_rejection(
            self.provider_payment(id='pay_different'), 'Payment ID did not match',
        )

    def test_wrong_provider_order_id_is_rejected(self):
        self.assert_provider_rejection(
            self.provider_payment(order_id='order_different'), 'does not match exactly one order attempt',
        )

    def test_amount_mismatch_is_rejected(self):
        self.assert_provider_rejection(self.provider_payment(amount=14999), 'Provider amount does not match')

    def test_currency_mismatch_is_rejected(self):
        self.assert_provider_rejection(self.provider_payment(currency='USD'), 'currency is not INR')

    def test_payment_not_captured_is_rejected(self):
        self.assert_provider_rejection(self.provider_payment(status='authorized'), 'does not report this payment as captured')

    def test_existing_capture_event_is_rejected_without_provider_fetch(self):
        PaymentEvent.objects.create(
            order=self.order,
            attempt=self.attempt,
            provider_event_id='existing-event',
            provider_capture_id=self.payment_id,
            amount=Decimal('150.00'),
            currency='INR',
            captured_at=timezone.now(),
            processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
        )
        with patch('payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment') as fetch:
            with self.assertRaisesMessage(CommandError, 'conflicting capture record'):
                self.run_command(confirm=True)
        fetch.assert_not_called()

    def test_existing_refund_is_rejected_without_provider_fetch(self):
        capture = PaymentEvent.objects.create(
            order=self.order,
            attempt=self.attempt,
            provider_event_id='prior-event',
            provider_capture_id='pay_prior_capture',
            amount=Decimal('150.00'),
            currency='INR',
            captured_at=timezone.now(),
            processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
        )
        Refund.objects.create(
            order=self.order,
            payment_event=capture,
            amount=Decimal('150.00'),
            currency='INR',
            reason_code=Refund.ReasonCode.LATE_CAPTURE,
        )
        with patch('payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment') as fetch:
            with self.assertRaisesMessage(CommandError, 'already has a payment event'):
                self.run_command(confirm=True)
        fetch.assert_not_called()

    def test_nonexpired_reservation_is_rejected(self):
        InventoryReservation._base_manager.filter(pk=self.reservation.pk).update(
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        with patch('payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment') as fetch:
            with self.assertRaisesMessage(CommandError, 'reservations are missing, live, or inconsistent'):
                self.run_command(confirm=True)
        fetch.assert_not_called()
        self.assert_unchanged()

    def test_duplicate_command_does_not_fetch_or_submit_refund_again(self):
        with patch(
            'payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=self.payment,
        ) as fetch, patch(
            'payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund',
            side_effect=lambda refund_id: Refund.objects.get(pk=refund_id),
        ) as submit:
            self.run_command(confirm=True)
            self.output = StringIO()
            self.run_command(confirm=True)

        self.assertEqual(fetch.call_count, 1)
        submit.assert_called_once()
        self.assertIn('no provider refund request was repeated', self.output.getvalue())
        self.assertEqual(PaymentEvent.objects.filter(order=self.order).count(), 1)
        self.assertEqual(Refund.objects.filter(order=self.order).count(), 1)

    def test_provider_api_failure_leaves_database_unchanged(self):
        with patch(
            'payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            side_effect=RazorpayTransportError,
        ), patch('payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund') as submit:
            with self.assertRaisesMessage(CommandError, 'could not be independently verified'):
                self.run_command(confirm=True)
        submit.assert_not_called()
        self.assert_unchanged()

    def test_refund_submission_uncertainty_keeps_durable_capture_and_request(self):
        with patch(
            'payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=self.payment,
        ), patch(
            'payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund',
            side_effect=RazorpayUnavailable,
        ):
            with self.assertRaisesMessage(CommandError, 'did not reach a confirmed outcome'):
                self.run_command(confirm=True)

        capture = PaymentEvent.objects.get(order=self.order, provider_capture_id=self.payment_id)
        refund = Refund.objects.get(payment_event=capture)
        self.assertEqual(refund.status, Refund.Status.REQUESTED)
        self.assertEqual(self.order.payment_events.count(), 1)

    def test_failure_inside_recording_transaction_rolls_back_all_recovery_changes(self):
        from payments.management.commands import recover_razorpay_late_capture as command_module

        original = command_module.record_verified_online_payment

        def record_then_fail(**kwargs):
            original(**kwargs)
            raise RuntimeError('injected rollback')

        with patch(
            'payments.management.commands.recover_razorpay_late_capture.RazorpayClient.fetch_payment',
            return_value=self.payment,
        ), patch(
            'payments.management.commands.recover_razorpay_late_capture.record_verified_online_payment',
            side_effect=record_then_fail,
        ), patch('payments.management.commands.recover_razorpay_late_capture.submit_razorpay_refund') as submit:
            with self.assertRaises(RuntimeError):
                self.run_command(confirm=True)

        submit.assert_not_called()
        self.assert_unchanged()

