from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from datetime import date
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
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
from apps.payments.models import PaymentEvent, PaymentProviderOperation, Refund
from apps.payments.services import (
    record_verified_online_payment,
    record_verified_refund_completion,
)
from apps.checkout.services import (
    create_checkout_intent_from_cart,
    create_order_from_cart,
    fulfill_checkout_intent,
)
from apps.payments.services import record_verified_checkout_intent_capture
from apps.payments.tests.helpers import create_legacy_pending_order
from apps.wallet.models import Wallet, WalletHold, WalletTransaction
from apps.wallet.services import credit_wallet


class CustomerRefundFixtureMixin:
    def setUp(self):
        super().setUp()
        self.customer = self.make_user('refund-customer', 'customer')
        self.other_customer = self.make_user('refund-other-customer', 'customer')
        self.admin = self.make_user('refund-admin', 'admin')
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Refund Recipient',
            phone_number='9876543210',
            address_line_1='5 Refund Street',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        self.other_address = Address.objects.create(
            user=self.other_customer,
            full_name='Other Recipient',
            phone_number='9876543211',
            address_line_1='6 Refund Street',
            city='Kochi',
            state='Kerala',
            postal_code='682002',
            country='India',
        )
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        category = Category.objects.create(name='Customer Refund Category')
        self.product = Product.objects.create(
            name='Customer Refund Chair',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=100,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        self.cart = Cart.objects.create(customer=self.customer)
        self.client = APIClient()

    @staticmethod
    def make_user(username, role):
        return User.objects.create_user(
            username=username,
            email=f'{username}@example.com',
            password='SafePassword123!',
            role=role,
        )

    def make_order(self, payment_method=Order.PaymentMethod.RAZORPAY):
        if payment_method == Order.PaymentMethod.RAZORPAY:
            return create_legacy_pending_order(
                customer=self.customer,
                address=self.address,
                product=self.product,
                quantity=1,
                shipping=Decimal('50.00'),
            )
        CartItem.objects.create(cart=self.cart, product=self.product, quantity=1)
        return create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=payment_method,
        )

    def make_paid_online_order(self, provider_reference='refund-capture'):
        order = self.make_order()
        attempt = order.payment_attempts.get()
        attempt.provider_order_id = f'legacy-provider-order-{uuid4().hex}'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        record_verified_online_payment(
            order_id=order.pk,
            provider_reference=provider_reference,
            provider_event_id=f'event-{provider_reference}',
            payment_attempt_id=attempt.pk,
        )
        order.refresh_from_db()
        return order, order.payment_events.get(provider_capture_id=provider_reference)

    def make_wallet_tender_order(self, payment_method, wallet_contribution):
        credit_wallet(
            customer=self.customer,
            amount=wallet_contribution,
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_wallet_funding',
            reference_id=str(uuid4()),
        )
        CartItem.objects.create(cart=self.cart, product=self.product, quantity=1)
        intent = create_checkout_intent_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=payment_method,
            wallet_amount_inclusive=wallet_contribution,
            idempotency_key=uuid4(),
        )
        if payment_method == Order.PaymentMethod.RAZORPAY:
            attempt = intent.payment_attempts.get()
            attempt.provider_order_id = f'wallet_mixed_{uuid4().hex}'
            attempt.save(update_fields={'provider_order_id', 'updated_at'})
            order = record_verified_checkout_intent_capture(
                intent_id=intent.pk,
                payment_attempt_id=attempt.pk,
                provider_reference=f'wallet-mixed-capture-{uuid4().hex}',
                provider_event_id=f'wallet-mixed-event-{uuid4().hex}',
                captured_amount=intent.razorpay_amount_inclusive,
                provider_order_id=attempt.provider_order_id,
                captured_currency=attempt.currency,
            )
        else:
            fulfill_checkout_intent(intent_id=intent.pk)
            order = Order.objects.get(checkout_intent=intent)
        intent.refresh_from_db()
        return order, intent

    def cancel(self, order, *, actor=None, reason='No longer needed', key=None):
        return order.transition_to(
            Order.Status.CANCELLED,
            actor=actor or self.customer,
            reason=reason,
            idempotency_key=key or uuid4(),
        )

    def add_provider_refund(self, order, capture, amount, *, status=Refund.Status.REQUESTED):
        refund = Refund.objects.create(
            order=order,
            payment_event=capture,
            amount=Decimal(amount),
            currency='INR',
            reason_code=Refund.ReasonCode.ADDITIONAL_CAPTURE,
            reason='Existing provider refund allocation.',
            requested_by=self.admin,
        )
        if status == Refund.Status.FAILED:
            from apps.payments.razorpay_services import _record_refund_failure

            return _record_refund_failure(
                refund,
                f'refund-failed-fixture-{uuid4().hex}',
            )
        if status != Refund.Status.REQUESTED:
            raise ValueError('Test refunds must be transitioned through their lifecycle service.')
        return refund


class CustomerRefundRequestServiceTests(CustomerRefundFixtureMixin, TestCase):
    def test_customer_cancellation_automatically_credits_verified_capture_once(self):
        order, capture = self.make_paid_online_order()
        key = uuid4()

        cancelled = self.cancel(order, key=key)
        replay = self.cancel(order, key=key)

        capture.refresh_from_db()
        order.refresh_from_db()
        self.product.refresh_from_db()
        wallet = Wallet.objects.get(customer=self.customer)
        self.assertEqual(cancelled.pk, replay.pk)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertEqual(wallet.balance, order.payable_total_inclusive)
        credit = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_type='order_pre_shipment_cancellation',
            reference_id=str(order.pk),
        )
        self.assertEqual(credit.amount, order.payable_total_inclusive)
        self.assertEqual(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        ).count(), 1)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertFalse(Refund.objects.filter(payment_event=capture).exists())
        self.assertEqual(self.product.stock_quantity, 100)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())

    def test_customer_cancellation_eligibility_includes_placement_date(self):
        order, _ = self.make_paid_online_order('placement-day-capture')
        with patch('apps.orders.models.timezone.localdate', side_effect=(date(2025, 1, 1), date(2025, 1, 1))):
            self.cancel(order)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertTrue(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        ).exists())

    def test_customer_cancellation_is_eligible_on_the_final_calendar_day(self):
        order, _ = self.make_paid_online_order('final-day-capture')
        with patch('apps.orders.models.timezone.localdate', side_effect=(date(2025, 1, 1), date(2025, 1, 7))):
            self.cancel(order)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertTrue(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        ).exists())

    def test_customer_cancellation_is_rejected_on_the_first_ineligible_date(self):
        order, _ = self.make_paid_online_order('after-window-capture')
        self.product.refresh_from_db()
        with patch('apps.orders.models.timezone.localdate', side_effect=(date(2025, 1, 1), date(2025, 1, 8))):
            with self.assertRaises(ValidationError):
                self.cancel(order)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.product.stock_quantity, 99)
        self.assertFalse(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
        ).exists())

    def test_wallet_only_cancellation_credits_only_the_consumed_debit(self):
        order, intent = self.make_wallet_tender_order(Order.PaymentMethod.WALLET, Decimal('150.00'))
        hold = WalletHold.objects.get(checkout_intent=intent)
        debit = WalletTransaction.objects.get(idempotency_key=hold.idempotency_key)

        self.cancel(order)

        wallet = Wallet.objects.get(customer=self.customer)
        credit = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        )
        self.assertEqual(hold.status, WalletHold.Status.CONSUMED)
        self.assertEqual(debit.amount, Decimal('150.00'))
        self.assertEqual(credit.amount, debit.amount)
        self.assertEqual(wallet.balance, Decimal('150.00'))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)

    def test_mixed_tender_cancellation_credits_wallet_debit_and_verified_capture(self):
        order, intent = self.make_wallet_tender_order(Order.PaymentMethod.RAZORPAY, Decimal('30.00'))
        hold = WalletHold.objects.get(checkout_intent=intent)
        debit = WalletTransaction.objects.get(idempotency_key=hold.idempotency_key)
        capture = PaymentEvent.objects.get(checkout_intent=intent)

        self.cancel(order)

        credit = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        )
        self.assertEqual(credit.amount, debit.amount + capture.amount)
        self.assertEqual(credit.amount, Decimal('150.00'))

    def test_capture_linked_wallet_compensation_is_not_credited_twice_on_cancellation(self):
        order, intent = self.make_wallet_tender_order(Order.PaymentMethod.RAZORPAY, Decimal('30.00'))
        attempt = intent.payment_attempts.get()
        extra_reference = f'extra-capture-{uuid4().hex}'
        extra = record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference=extra_reference,
            provider_event_id=f'event-{extra_reference}',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
        )
        self.assertIsNone(extra)
        compensation = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.ADDITIONAL_CAPTURE_AUTO_REFUND,
            reference_id=extra_reference,
        )

        self.cancel(order)

        cancellation_credit = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        )
        self.assertEqual(cancellation_credit.amount, Decimal('150.00'))
        self.assertEqual(compensation.amount, intent.razorpay_amount_inclusive)
        self.assertEqual(WalletTransaction.objects.filter(reference_id=str(order.pk)).count(), 1)

    def test_admin_cancellation_uses_the_same_request_policy_and_records_source(self):
        order, _ = self.make_paid_online_order('admin-cancel-capture')

        self.cancel(order, actor=self.admin, reason='Admin cancelled before dispatch.')

        request = CustomerRefundRequest.objects.get(order=order)
        self.assertEqual(request.source, CustomerRefundRequest.Source.ADMIN)
        self.assertEqual(request.customer_id, self.customer.pk)
        self.assertEqual(request.reason, 'Admin cancelled before dispatch.')
        self.assertEqual(request.status, CustomerRefundRequest.Status.PENDING_REVIEW)

    def test_request_creation_failure_rolls_back_cancellation_and_stock_restoration(self):
        order, _ = self.make_paid_online_order('rollback-capture')

        with patch.object(
            CustomerRefundRequest,
            'save',
            side_effect=ValidationError('Simulated request persistence failure.'),
        ):
            with self.assertRaises(ValidationError):
                self.cancel(order, actor=self.admin)

        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.product.stock_quantity, 99)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists())

    def test_uncollected_cod_cancellation_creates_no_refund_request(self):
        order = self.make_order(Order.PaymentMethod.COD)
        self.cancel(order)

        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertFalse(Refund.objects.filter(order=order).exists())
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)

    def test_collected_cod_cannot_enter_cancelled_order_refund_workflow(self):
        order = self.make_order(Order.PaymentMethod.COD)
        order.transition_to(Order.Status.PROCESSING, actor=self.admin, reason='Processing.', idempotency_key=uuid4())
        order.transition_to(Order.Status.SHIPPED, actor=self.admin, reason='Handed to courier.', idempotency_key=uuid4())
        order.transition_to(Order.Status.OUT_FOR_DELIVERY, actor=self.admin, reason='Out for delivery.', idempotency_key=uuid4())
        order.record_cod_collection(actor=self.admin, idempotency_key=uuid4())

        with self.assertRaises(ValidationError):
            self.cancel(order)

        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.OUT_FOR_DELIVERY)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())

    def test_delivered_online_order_cannot_create_a_refund_request(self):
        order, _ = self.make_paid_online_order('delivered-capture')
        order.transition_to(Order.Status.PROCESSING, actor=self.admin, reason='Processing.', idempotency_key=uuid4())
        order.transition_to(Order.Status.SHIPPED, actor=self.admin, reason='Handed to courier.', idempotency_key=uuid4())
        order.transition_to(Order.Status.OUT_FOR_DELIVERY, actor=self.admin, reason='Out for delivery.', idempotency_key=uuid4())
        order.transition_to(Order.Status.DELIVERED, actor=self.admin, reason='Delivered.', idempotency_key=uuid4())

        with self.assertRaises(ValidationError):
            self.cancel(order)

        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())

    def test_failed_provider_refund_is_ignored_and_succeeded_allocation_is_counted(self):
        order, capture = self.make_paid_online_order('allocation-capture-a')
        completed_request = self.add_provider_refund(order, capture, '30.00')
        failed = self.add_provider_refund(order, capture, '10.00', status=Refund.Status.FAILED)
        completed = record_verified_refund_completion(
            refund_id=completed_request.pk,
            order_id=order.pk,
            payment_event_id=capture.pk,
            provider_refund_id='refund-allocation-completed',
        )
        self.cancel(order)

        credit = WalletTransaction.objects.get(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        )
        self.assertEqual(credit.amount, Decimal('120.00'))
        self.assertEqual(completed.status, Refund.Status.SUCCEEDED)
        self.assertEqual(failed.status, Refund.Status.FAILED)
        self.assertIsNone(failed.completed_at)
        self.assertTrue(failed.provider_refund_id)

    def test_requested_provider_refund_blocks_customer_cancellation(self):
        order, capture = self.make_paid_online_order('already-allocated-capture')
        existing = self.add_provider_refund(order, capture, '20.00')

        with self.assertRaisesMessage(ValidationError, 'provider refund is still requested or processing'):
            self.cancel(order)

        existing.refresh_from_db()
        self.assertEqual(existing.status, Refund.Status.REQUESTED)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.product.stock_quantity, 99)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists())

    def test_processing_provider_refund_blocks_customer_cancellation(self):
        order, capture = self.make_paid_online_order('processing-refund-capture')
        refund = self.add_provider_refund(order, capture, '20.00')
        Refund._base_manager.filter(pk=refund.pk).update(status=Refund.Status.PROCESSING)

        with self.assertRaisesMessage(ValidationError, 'provider refund is still requested or processing'):
            self.cancel(order)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertFalse(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
        ).exists())

    def test_uncertain_provider_refund_operation_blocks_cancellation(self):
        order, capture = self.make_paid_online_order('uncertain-refund-capture')
        refund = self.add_provider_refund(order, capture, '20.00', status=Refund.Status.FAILED)
        operation = PaymentProviderOperation.objects.create(
            operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
            refund=refund,
            idempotency_key=uuid4(),
            request_fingerprint='a' * 64,
        )
        from apps.payments.razorpay_services import _set_operation

        _set_operation(operation, PaymentProviderOperation.Status.SUBMITTING)
        _set_operation(operation, PaymentProviderOperation.Status.UNKNOWN)

        with self.assertRaisesMessage(
            ValidationError,
            'A related provider operation has an uncertain outcome and requires reconciliation.',
        ):
            self.cancel(order)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)

    def test_missing_wallet_debit_rolls_back_mixed_tender_cancellation(self):
        order, intent = self.make_wallet_tender_order(Order.PaymentMethod.RAZORPAY, Decimal('30.00'))
        hold = WalletHold.objects.get(checkout_intent=intent)
        WalletTransaction._base_manager.filter(idempotency_key=hold.idempotency_key).delete()
        self.product.refresh_from_db()

        with self.assertRaisesMessage(ValidationError, 'original consumed Wallet debit is missing or inconsistent'):
            self.cancel(order)

        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.product.stock_quantity, 99)
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists())
        self.assertFalse(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
        ).exists())

    def test_wallet_credit_failure_rolls_back_cancellation_and_stock_restoration(self):
        order, _ = self.make_paid_online_order('wallet-credit-rollback')
        with patch(
            'apps.wallet.services.credit_wallet',
            side_effect=ValidationError('Simulated Wallet ledger failure.'),
        ):
            with self.assertRaisesMessage(ValidationError, 'Simulated Wallet ledger failure.'):
                self.cancel(order)

        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(self.product.stock_quantity, 99)
        self.assertFalse(order.status_history.filter(new_status=Order.Status.CANCELLED).exists())
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists())
        self.assertFalse(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
        ).exists())

    def test_reconciliation_only_capture_is_not_automatically_requested(self):
        order, capture = self.make_paid_online_order('ambiguous-capture')
        PaymentEvent._base_manager.filter(pk=capture.pk).update(
            processing_status=PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED,
            reconciliation_note='Fixture represents a legacy capture requiring manual review.',
        )

        with self.assertRaisesMessage(ValidationError, 'requires reconciliation'):
            self.cancel(order)

        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertFalse(Refund.objects.filter(order=order).exists())
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)

    def test_mismatched_capture_amount_blocks_automatic_wallet_credit(self):
        order, capture = self.make_paid_online_order('mismatched-capture')
        PaymentEvent._base_manager.filter(pk=capture.pk).update(amount=capture.amount + Decimal('1.00'))

        with self.assertRaisesMessage(ValidationError, 'does not match the Order, attempt, amount, or INR currency'):
            self.cancel(order)

        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertFalse(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
        ).exists())

    def test_late_capture_after_unpaid_cancellation_keeps_provider_compensation_path(self):
        order = self.make_order()
        self.cancel(order)

        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference='late-capture-after-cancel',
            provider_event_id='late-event-after-cancel',
        )

        capture = PaymentEvent.objects.get(provider_capture_id='late-capture-after-cancel')
        self.assertEqual(result.disposition, 'refund_required')
        self.assertTrue(Refund.objects.filter(payment_event=capture, status=Refund.Status.REQUESTED).exists())
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())


class AdminCustomerRefundRequestAPITests(CustomerRefundFixtureMixin, TestCase):
    def make_request(self):
        order, _ = self.make_paid_online_order('api-capture')
        self.cancel(order, actor=self.admin)
        return CustomerRefundRequest.objects.get(order=order)

    def test_admin_list_is_paginated_and_customer_and_anonymous_are_denied(self):
        refund_request = self.make_request()
        url = reverse('admin-customer-refund-request-list')

        admin_client = APIClient()
        admin_client.force_authenticate(self.admin)
        response = admin_client.get(url)
        customer_client = APIClient()
        customer_client.force_authenticate(self.customer)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['refund_requests'][0]['id'], refund_request.pk)
        self.assertEqual(customer_client.get(url).status_code, 403)
        self.assertEqual(APIClient().get(url).status_code, 401)

    def test_admin_approval_is_idempotent_and_does_not_credit_or_submit_refund(self):
        refund_request = self.make_request()
        order = refund_request.order
        self.product.refresh_from_db()
        stock_before = self.product.stock_quantity
        movements_before = InventoryMovement.objects.filter(order_item__order=order).count()
        url = reverse('admin-customer-refund-request-approve', args=[refund_request.pk])
        admin_client = APIClient()
        admin_client.force_authenticate(self.admin)

        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund') as submit_refund:
            first = admin_client.post(url, {}, format='json')
            replay = admin_client.post(url, {}, format='json')

        refund_request.refresh_from_db()
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(refund_request.status, CustomerRefundRequest.Status.APPROVED)
        self.assertEqual(refund_request.decided_by_id, self.admin.pk)
        self.assertIsNotNone(refund_request.decided_at)
        self.assertIn('not part of this operation', first.data['message'])
        self.assertFalse(Refund.objects.filter(order=refund_request.order).exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, stock_before)
        self.assertEqual(
            InventoryMovement.objects.filter(order_item__order=order).count(),
            movements_before,
        )
        submit_refund.assert_not_called()

    def test_admin_rejection_requires_trimmed_reason_and_is_audited(self):
        refund_request = self.make_request()
        url = reverse('admin-customer-refund-request-reject', args=[refund_request.pk])
        admin_client = APIClient()
        admin_client.force_authenticate(self.admin)

        missing = admin_client.post(url, {}, format='json')
        whitespace = admin_client.post(url, {'rejection_reason': '  \t '}, format='json')
        accepted = admin_client.post(url, {'rejection_reason': '  Policy requires evidence.  '}, format='json')

        refund_request.refresh_from_db()
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(whitespace.status_code, 400)
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.assertEqual(refund_request.status, CustomerRefundRequest.Status.REJECTED)
        self.assertEqual(refund_request.rejection_reason, 'Policy requires evidence.')
        self.assertEqual(refund_request.decided_by_id, self.admin.pk)

    def test_admin_decision_endpoints_deny_customer_and_anonymous(self):
        refund_request = self.make_request()
        url = reverse('admin-customer-refund-request-approve', args=[refund_request.pk])
        customer_client = APIClient()
        customer_client.force_authenticate(self.customer)
        blocked_admin = self.make_user('blocked-refund-admin', 'admin')
        blocked_admin.is_blocked = True
        blocked_admin.save(update_fields={'is_blocked'})
        blocked_admin_client = APIClient()
        blocked_admin_client.force_authenticate(blocked_admin)

        self.assertEqual(customer_client.post(url, {}, format='json').status_code, 403)
        self.assertEqual(blocked_admin_client.post(url, {}, format='json').status_code, 403)
        self.assertEqual(APIClient().post(url, {}, format='json').status_code, 401)
        refund_request.refresh_from_db()
        self.assertEqual(refund_request.status, CustomerRefundRequest.Status.PENDING_REVIEW)

    def test_customer_cancellation_api_credits_wallet_without_provider_refund(self):
        order, _ = self.make_paid_online_order('api-no-provider-refund')
        self.client.force_authenticate(self.customer)

        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund') as submit_refund:
            response = self.client.post(
                reverse('customer-order-cancel', args=[order.pk]),
                {'reason': 'Ordered by mistake', 'idempotency_key': str(uuid4())},
                format='json',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertFalse(Refund.objects.filter(order=order).exists())
        self.assertTrue(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order.pk),
        ).exists())
        submit_refund.assert_not_called()


class CustomerRefundRequestPostgreSQLConcurrencyTests(
    CustomerRefundFixtureMixin,
    TransactionTestCase,
):
    reset_sequences = True

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_same_cancellation_creates_one_wallet_credit_and_one_stock_restore(self):
        order, _ = self.make_paid_online_order('concurrent-refund-capture')
        order_id = order.pk
        customer_id = self.customer.pk
        key = uuid4()
        barrier = Barrier(2)

        def cancel_in_thread():
            close_old_connections()
            try:
                thread_order = Order.objects.get(pk=order_id)
                thread_customer = User.objects.get(pk=customer_id)
                barrier.wait(timeout=5)
                return thread_order.transition_to(
                    Order.Status.CANCELLED,
                    actor=thread_customer,
                    reason='Concurrent cancellation.',
                    idempotency_key=key,
                ).status
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: cancel_in_thread(), range(2)))

        self.assertEqual(results, [Order.Status.CANCELLED, Order.Status.CANCELLED])
        self.assertEqual(CustomerRefundRequest.objects.filter(order_id=order_id).count(), 0)
        self.assertEqual(WalletTransaction.objects.filter(
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            reference_id=str(order_id),
        ).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order_id=order_id,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)

