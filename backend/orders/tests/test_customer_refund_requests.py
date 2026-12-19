from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Address, User
from cart.models import Cart, CartItem
from orders.models import CustomerRefundRequest, Order
from inventory.models import InventoryMovement

from catalog.models import (
    Category,
    CommerceConfiguration,
    Product,
)
from payments.models import PaymentEvent, Refund
from payments.services import (
    record_verified_online_payment,
    record_verified_refund_completion,
)
from orders.services import create_order_from_cart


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
        CartItem.objects.create(cart=self.cart, product=self.product, quantity=1)
        return create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=payment_method,
        )

    def make_paid_online_order(self, provider_reference='refund-capture'):
        order = self.make_order()
        record_verified_online_payment(
            order_id=order.pk,
            provider_reference=provider_reference,
            provider_event_id=f'event-{provider_reference}',
        )
        order.refresh_from_db()
        return order, order.payment_events.get(provider_capture_id=provider_reference)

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
            from payments.razorpay_services import _record_refund_failure

            return _record_refund_failure(
                refund,
                f'refund-failed-fixture-{uuid4().hex}',
            )
        if status != Refund.Status.REQUESTED:
            raise ValueError('Test refunds must be transitioned through their lifecycle service.')
        return refund


class CustomerRefundRequestServiceTests(CustomerRefundFixtureMixin, TestCase):
    def test_customer_cancellation_creates_one_request_and_restores_inventory_once(self):
        order, capture = self.make_paid_online_order()
        key = uuid4()

        cancelled = self.cancel(order, key=key)
        replay = self.cancel(order, key=key)

        request = CustomerRefundRequest.objects.get(order=order)
        capture.refresh_from_db()
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(cancelled.pk, replay.pk)
        self.assertEqual(request.customer_id, self.customer.pk)
        self.assertEqual(request.amount, order.payable_total_inclusive)
        self.assertEqual(request.currency, 'INR')
        self.assertEqual(request.source, CustomerRefundRequest.Source.CUSTOMER)
        self.assertEqual(request.status, CustomerRefundRequest.Status.PENDING_REVIEW)
        self.assertEqual(request.reason, 'No longer needed')
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertFalse(Refund.objects.filter(payment_event=capture).exists())
        self.assertEqual(self.product.stock_quantity, 100)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)
        self.assertEqual(CustomerRefundRequest.objects.filter(order=order).count(), 1)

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
                self.cancel(order)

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

    def test_multiple_capture_allocations_count_pending_and_completed_once(self):
        order, capture = self.make_paid_online_order('allocation-capture-a')
        pending_first = self.add_provider_refund(order, capture, '20.00')
        completed_request = self.add_provider_refund(order, capture, '30.00')
        failed = self.add_provider_refund(order, capture, '10.00', status=Refund.Status.FAILED)
        completed = record_verified_refund_completion(
            refund_id=completed_request.pk,
            order_id=order.pk,
            payment_event_id=capture.pk,
            provider_refund_id='refund-allocation-completed',
        )
        second_capture = PaymentEvent.objects.create(
            order=order,
            attempt=order.payment_attempts.get(),
            provider='razorpay',
            provider_event_id='event-allocation-capture-b',
            provider_capture_id='allocation-capture-b',
            amount=Decimal('20.00'),
            currency='INR',
            captured_at=timezone.now(),
            processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
        )
        pending_second = self.add_provider_refund(order, second_capture, '10.00')

        self.cancel(order)

        request = CustomerRefundRequest.objects.get(order=order)
        self.assertEqual(request.amount, Decimal('110.00'))
        self.assertEqual(pending_first.status, Refund.Status.REQUESTED)
        self.assertEqual(completed.status, Refund.Status.SUCCEEDED)
        self.assertEqual(failed.status, Refund.Status.FAILED)
        self.assertIsNone(failed.completed_at)
        self.assertTrue(failed.provider_refund_id)
        self.assertEqual(pending_second.status, Refund.Status.REQUESTED)
        self.assertEqual(Refund.objects.filter(order=order).count(), 4)

    def test_refund_request_is_capped_at_original_payable_including_shipping(self):
        order, capture = self.make_paid_online_order('cap-capture-a')
        second_capture = PaymentEvent.objects.create(
            order=order,
            attempt=order.payment_attempts.get(),
            provider='razorpay',
            provider_event_id='event-cap-capture-b',
            provider_capture_id='cap-capture-b',
            amount=Decimal('200.00'),
            currency='INR',
            captured_at=timezone.now(),
            processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
        )
        self.add_provider_refund(order, second_capture, '10.00')
        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(capture.amount, order.payable_total_inclusive)

        self.cancel(order)

        request = CustomerRefundRequest.objects.get(order=order)
        self.assertEqual(request.amount, order.payable_total_inclusive)
        self.assertGreater(order.payable_total_inclusive, order.items_subtotal_inclusive)

    def test_existing_full_provider_allocation_is_preserved_without_duplicate_request(self):
        order, capture = self.make_paid_online_order('already-allocated-capture')
        existing = self.add_provider_refund(
            order,
            capture,
            order.payable_total_inclusive,
        )

        self.cancel(order)

        existing.refresh_from_db()
        self.assertEqual(existing.status, Refund.Status.REQUESTED)
        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertEqual(Refund.objects.filter(order=order).count(), 1)

    def test_reconciliation_only_capture_is_not_automatically_requested(self):
        order, capture = self.make_paid_online_order('ambiguous-capture')
        PaymentEvent._base_manager.filter(pk=capture.pk).update(
            processing_status=PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED,
            reconciliation_note='Fixture represents a legacy capture requiring manual review.',
        )

        self.cancel(order)

        self.assertFalse(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertFalse(Refund.objects.filter(order=order).exists())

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
        self.cancel(order)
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

        with patch('payments.razorpay_provider.RazorpayClient.create_refund') as submit_refund:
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

    def test_customer_cancellation_api_never_submits_provider_refund(self):
        order, _ = self.make_paid_online_order('api-no-provider-refund')
        self.client.force_authenticate(self.customer)

        with patch('payments.razorpay_provider.RazorpayClient.create_refund') as submit_refund:
            response = self.client.post(
                reverse('customer-order-cancel', args=[order.pk]),
                {'reason': 'Ordered by mistake', 'idempotency_key': str(uuid4())},
                format='json',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(CustomerRefundRequest.objects.filter(order=order).exists())
        self.assertFalse(Refund.objects.filter(order=order).exists())
        submit_refund.assert_not_called()


class CustomerRefundRequestPostgreSQLConcurrencyTests(
    CustomerRefundFixtureMixin,
    TransactionTestCase,
):
    reset_sequences = True

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_same_cancellation_creates_one_request_and_one_stock_restore(self):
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
        self.assertEqual(CustomerRefundRequest.objects.filter(order_id=order_id).count(), 1)
        self.assertEqual(InventoryMovement.objects.filter(
            order_item__order_id=order_id,
            movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).count(), 1)

