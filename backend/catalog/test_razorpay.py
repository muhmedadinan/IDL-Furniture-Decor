import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.cache import cache
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Address, User
from .models import (
    Cart, CartItem, Category, CommerceConfiguration,
    Order, PaymentAttempt, PaymentEvent, PaymentProviderOperation, Product,
    RazorpayWebhookEvent, Refund,
)
from .razorpay_provider import RazorpayTransportError
from .razorpay_services import RazorpayConflict, create_razorpay_order
from .services import create_order_from_cart, record_verified_online_payment

TEST_SETTINGS = {
    'RAZORPAY_MODE': 'test',
    'RAZORPAY_KEY_ID': 'rzp_test_public',
    'RAZORPAY_KEY_SECRET': 'not-a-real-secret',
    'RAZORPAY_WEBHOOK_SECRET': 'not-a-real-webhook-secret',
}


@override_settings(**TEST_SETTINGS)
class RazorpayIntegrationTests(TestCase):
    def setUp(self):
        self.customer = self.user('razorpay-customer', 'customer')
        self.other = self.user('razorpay-other', 'customer')
        self.admin = self.user('razorpay-admin', 'admin')
        self.address = self.address_for(self.customer)
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        category = Category.objects.create(name='Razorpay Test')
        self.product = Product.objects.create(
            name='Test Product', price=Decimal('100.00'), category=category,
            stock_quantity=5, maximum_quantity_per_customer=5, is_published=True,
        )
        cart = Cart.objects.create(customer=self.customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)
        self.order = create_order_from_cart(
            customer=self.customer, delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )
        self.attempt = self.order.payment_attempts.get()
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    @staticmethod
    def user(name, role):
        return User.objects.create_user(
            username=name, email=f'{name}@example.com', password='SecurePass123!', role=role,
        )

    @staticmethod
    def address_for(user):
        return Address.objects.create(
            user=user, full_name='Buyer Name', phone_number='9876543210',
            address_line_1='1 Payment Street', city='Kochi', state='Kerala',
            postal_code='682001', country='India',
        )

    def create_url(self, order=None):
        return reverse('customer-razorpay-order-create', kwargs={'order_id': (order or self.order).pk})

    def verify_url(self):
        return reverse('customer-razorpay-payment-verify', kwargs={'order_id': self.order.pk})

    @staticmethod
    def signature(secret, value):
        return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()

    def make_order_provider_response(self, amount, currency, receipt):
        return {'id': 'order_test_1', 'amount': amount, 'currency': currency, 'receipt': receipt}

    def test_create_order_uses_database_amount_and_reuses_provider_order(self):
        with patch('catalog.razorpay_provider.RazorpayClient.create_order',
                   side_effect=self.make_order_provider_response) as create:
            first = self.client.post(self.create_url(), {}, format='json')
            first_operation = PaymentProviderOperation.objects.get(payment_attempt=self.attempt)
            fingerprint = first_operation.request_fingerprint
            idempotency_key = first_operation.idempotency_key
            second = self.client.post(self.create_url(), {}, format='json')
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(first.data['checkout'], {
            'key_id': 'rzp_test_public', 'razorpay_order_id': 'order_test_1',
            'amount': 15000, 'currency': 'INR', 'order_id': self.order.pk,
        })
        self.assertEqual(create.call_count, 1)
        self.assertNotIn('not-a-real-secret', str(first.data))
        self.attempt.refresh_from_db()
        self.assertEqual(self.attempt.provider_order_id, 'order_test_1')
        op = PaymentProviderOperation.objects.get(payment_attempt=self.attempt)
        self.assertEqual(op.status, PaymentProviderOperation.Status.SUCCEEDED)
        self.assertEqual(op.attempt_count, 1)
        self.assertEqual(op.idempotency_key.hex, uuid5(
            NAMESPACE_URL,
            f'idl:{PaymentProviderOperation.Type.CREATE_ORDER}:{self.attempt.pk}',
        ).hex)
        self.assertEqual(op.idempotency_key, idempotency_key)
        self.assertEqual(op.request_fingerprint, fingerprint)

    @override_settings(RAZORPAY_MODE='live')
    def test_unsupported_mode_returns_unavailable_without_calling_provider(self):
        with patch('catalog.razorpay_provider.RazorpayClient.create_order') as create:
            response = self.client.post(self.create_url(), {}, format='json')
        self.assertEqual(response.status_code, 503)
        create.assert_not_called()
        self.assertFalse(PaymentProviderOperation.objects.exists())

    def test_provider_operation_lifecycle_cannot_be_bypassed_or_deleted(self):
        operation = PaymentProviderOperation.objects.create(
            operation_type=PaymentProviderOperation.Type.CREATE_ORDER,
            payment_attempt=self.attempt,
            idempotency_key=uuid5(NAMESPACE_URL, f'test-op:{self.attempt.pk}'),
            request_fingerprint='c' * 64,
        )
        operation.status = PaymentProviderOperation.Status.SUCCEEDED
        operation.provider_reference_id = 'order_test_bypass'
        with self.assertRaises(ValidationError):
            operation.save()
        with self.assertRaises(ValidationError):
            PaymentProviderOperation.objects.filter(pk=operation.pk).update(
                status=PaymentProviderOperation.Status.SUCCEEDED,
            )
        with self.assertRaises(ValidationError):
            operation.delete()

    def test_provider_timeout_marks_unknown_and_reconciles_by_unique_receipt(self):
        with patch('catalog.razorpay_provider.RazorpayClient.create_order',
                   side_effect=RazorpayTransportError), \
                patch('catalog.razorpay_provider.RazorpayClient.find_order_by_receipt') as lookup:
            first = self.client.post(self.create_url(), {}, format='json')
            operation = PaymentProviderOperation.objects.get(payment_attempt=self.attempt)
            self.assertEqual(operation.status, PaymentProviderOperation.Status.UNKNOWN)
            expected_receipt = f'o{self.order.pk}-' + operation.idempotency_key.hex[:40 - len(f'o{self.order.pk}-')]
            lookup.return_value = {'items': [self.make_order_provider_response(15000, 'INR', expected_receipt)]}
            second = self.client.post(self.create_url(), {}, format='json')
            receipt = lookup.call_args.args[0] if lookup.called else None
        self.assertEqual(first.status_code, 503)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(receipt, expected_receipt)

    def test_ambiguous_order_reconciliation_never_creates_a_second_order(self):
        with patch('catalog.razorpay_provider.RazorpayClient.create_order', side_effect=RazorpayTransportError):
            self.client.post(self.create_url(), {}, format='json')
        with patch('catalog.razorpay_provider.RazorpayClient.find_order_by_receipt', return_value={'items': []}), \
                patch('catalog.razorpay_provider.RazorpayClient.create_order') as create:
            response = self.client.post(self.create_url(), {}, format='json')
        self.assertEqual(response.status_code, 409)
        create.assert_not_called()
        self.assertEqual(PaymentProviderOperation.objects.get().status,
                         PaymentProviderOperation.Status.RECONCILIATION_REQUIRED)

    def test_another_customers_order_is_not_visible_to_order_creation(self):
        other_address = self.address_for(self.other)
        other_cart = Cart.objects.create(customer=self.other)
        CartItem.objects.create(cart=other_cart, product=self.product, quantity=1)
        other_order = create_order_from_cart(
            customer=self.other, delivery_address=other_address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )
        response = self.client.post(self.create_url(other_order), {}, format='json')
        self.assertEqual(response.status_code, 404)

    def test_valid_checkout_signature_and_provider_capture_uses_existing_service(self):
        self.attempt.provider_order_id = 'order_test_1'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        payment_id = 'pay_test_1'
        signature = self.signature('not-a-real-secret', f'order_test_1|{payment_id}')
        payment = {'id': payment_id, 'order_id': 'order_test_1', 'status': 'captured',
                   'amount': 15000, 'currency': 'INR', 'created_at': int(timezone.now().timestamp())}
        with patch('catalog.razorpay_provider.RazorpayClient.fetch_payment', return_value=payment):
            response = self.client.post(self.verify_url(), {
                'razorpay_order_id': 'order_test_1', 'razorpay_payment_id': payment_id,
                'razorpay_signature': signature,
            }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(PaymentEvent.objects.get(order=self.order).provider_capture_id, payment_id)

    def test_invalid_signature_does_not_call_provider_or_change_order(self):
        self.attempt.provider_order_id = 'order_test_1'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        with patch('catalog.razorpay_provider.RazorpayClient.fetch_payment') as fetch:
            response = self.client.post(self.verify_url(), {
                'razorpay_order_id': 'order_test_1', 'razorpay_payment_id': 'pay_test_1',
                'razorpay_signature': '0' * 64,
            }, format='json')
        self.assertEqual(response.status_code, 400)
        fetch.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PENDING)
        self.assertFalse(self.order.payment_events.exists())

    def webhook(self, event_id, payload, *, raw=None, signature=None):
        body = raw or json.dumps(payload, separators=(',', ':')).encode()
        signature = signature or hmac.new(b'not-a-real-webhook-secret', body, hashlib.sha256).hexdigest()
        return self.client.post(reverse('razorpay-webhook'), body, content_type='application/json',
                                HTTP_X_RAZORPAY_EVENT_ID=event_id,
                                HTTP_X_RAZORPAY_SIGNATURE=signature)

    def payment_payload(self, kind='payment.captured', *, payment_id='pay_webhook_1'):
        event = 'captured' if kind.endswith('captured') else 'failed'
        return {'event': kind, 'payload': {'payment': {'entity': {
            'id': payment_id, 'order_id': 'order_webhook_1', 'status': event,
            'amount': 15000, 'currency': 'INR', 'created_at': int(timezone.now().timestamp()),
        }}}}

    def test_webhook_signature_and_duplicate_delivery_are_idempotent(self):
        self.attempt.provider_order_id = 'order_webhook_1'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        payload = self.payment_payload()
        first = self.webhook('evt_capture_1', payload)
        duplicate = self.webhook('evt_capture_1', payload)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(duplicate.status_code, 200, duplicate.content)
        self.assertFalse(first.json()['duplicate'])
        self.assertTrue(duplicate.json()['duplicate'])
        self.assertEqual(RazorpayWebhookEvent.objects.filter(provider_event_id='evt_capture_1').count(), 1)
        self.assertEqual(PaymentEvent.objects.filter(order=self.order).count(), 1)

    def test_invalid_or_tampered_raw_webhook_signature_is_rejected_before_persisting(self):
        payload = self.payment_payload()
        raw = json.dumps(payload, indent=2).encode()
        response = self.webhook('evt_invalid', payload, raw=raw, signature='0' * 64)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(RazorpayWebhookEvent.objects.filter(provider_event_id='evt_invalid').exists())

    def test_failed_payment_event_after_capture_does_not_downgrade_order(self):
        self.attempt.provider_order_id = 'order_webhook_1'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        self.webhook('evt_capture_first', self.payment_payload())
        response = self.webhook('evt_failure_late', self.payment_payload('payment.failed'))
        self.assertEqual(response.status_code, 200)
        self.order.refresh_from_db()
        self.attempt.refresh_from_db()
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.attempt.status, PaymentAttempt.Status.CAPTURED)

    def test_capture_webhook_after_checkout_verification_does_not_duplicate_capture(self):
        self.attempt.provider_order_id = 'order_webhook_1'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        record_verified_online_payment(
            order_id=self.order.pk, provider_reference='pay_webhook_1',
            provider_event_id='checkout-pay_webhook_1', payment_attempt_id=self.attempt.pk,
        )
        response = self.webhook('evt_capture_after_checkout', self.payment_payload())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(PaymentEvent.objects.filter(order=self.order).count(), 1)

    def test_refund_api_submission_uses_authoritative_amount_and_waits_for_provider_status(self):
        record_verified_online_payment(
            order_id=self.order.pk, provider_reference='pay_refund_1',
            provider_event_id='evt_capture_refund', payment_attempt_id=self.attempt.pk,
        )
        self.order.refresh_from_db()
        self.order.transition_to(Order.Status.CANCELLED, actor=self.customer,
                                 reason='Customer cancellation', idempotency_key=uuid4())
        refund = Refund.objects.get(order=self.order)
        admin = APIClient()
        admin.force_authenticate(self.admin)
        response_body = {'id': 'rfnd_test_1', 'payment_id': 'pay_refund_1',
                         'amount': 15000, 'currency': 'INR', 'status': 'pending'}
        with patch('catalog.razorpay_provider.RazorpayClient.create_refund', return_value=response_body) as submit, \
                patch('catalog.razorpay_provider.RazorpayClient.fetch_refund', return_value=response_body) as fetch:
            response = admin.post(reverse('admin-razorpay-refund-submit', kwargs={'refund_id': refund.pk}), {}, format='json')
            operation = PaymentProviderOperation.objects.get(refund=refund)
            response_retry = admin.post(
                reverse('admin-razorpay-refund-submit', kwargs={'refund_id': refund.pk}),
                {}, format='json',
            )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response_retry.status_code, 200, response_retry.data)
        self.assertEqual(response.data['message'], 'Refund submitted; provider confirmation is pending.')
        submit.assert_called_once()
        fetch.assert_called_once_with('rfnd_test_1')
        self.assertEqual(submit.call_args.args[1], 15000)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.REQUESTED)
        self.assertIsNone(refund.completed_at)
        operation = PaymentProviderOperation.objects.get(refund=refund)
        self.assertEqual(operation.status, PaymentProviderOperation.Status.SUCCEEDED)
        self.assertEqual(operation.idempotency_key.hex,
                         uuid5(NAMESPACE_URL, f'idl:{PaymentProviderOperation.Type.CREATE_REFUND}:{refund.pk}').hex)

    def test_admin_refund_endpoint_reports_provider_confirmed_completion(self):
        refund = self._cancelled_paid_order_refund('pay_refund_endpoint_completed')
        pending = {
            'id': 'rfnd_endpoint_completed', 'payment_id': 'pay_refund_endpoint_completed',
            'amount': 15000, 'currency': 'INR', 'status': 'pending',
        }
        completed = {**pending, 'status': 'processed'}
        admin = APIClient()
        admin.force_authenticate(self.admin)
        url = reverse('admin-razorpay-refund-submit', kwargs={'refund_id': refund.pk})
        with patch('catalog.razorpay_provider.RazorpayClient.create_refund', return_value=pending), \
                patch('catalog.razorpay_provider.RazorpayClient.fetch_refund', return_value=completed):
            first = admin.post(url, {}, format='json')
            second = admin.post(url, {}, format='json')

        refund.refresh_from_db()
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(first.data['message'], 'Refund submitted; provider confirmation is pending.')
        self.assertEqual(second.data['message'], 'The refund has been completed.')
        self.assertEqual(second.data['refund']['status'], Refund.Status.SUCCEEDED)
        self.assertEqual(refund.status, Refund.Status.SUCCEEDED)
        self.assertIsNotNone(refund.completed_at)

    def test_admin_refund_endpoint_reports_provider_confirmed_failure(self):
        refund = self._cancelled_paid_order_refund('pay_refund_endpoint_failed')
        failed = {
            'id': 'rfnd_endpoint_failed', 'payment_id': 'pay_refund_endpoint_failed',
            'amount': 15000, 'currency': 'INR', 'status': 'failed',
        }
        admin = APIClient()
        admin.force_authenticate(self.admin)
        with patch('catalog.razorpay_provider.RazorpayClient.create_refund', return_value=failed):
            response = admin.post(
                reverse('admin-razorpay-refund-submit', kwargs={'refund_id': refund.pk}),
                {}, format='json',
            )

        refund.refresh_from_db()
        self.assertEqual(response.status_code, 502)
        self.assertFalse(response.data['success'])
        self.assertEqual(response.data['message'], 'The provider confirmed that the refund failed.')
        self.assertEqual(response.data['refund']['status'], Refund.Status.FAILED)
        self.assertEqual(refund.status, Refund.Status.FAILED)
        self.assertIsNone(refund.completed_at)

    def test_admin_refund_endpoint_reports_unknown_and_reconciliation_states(self):
        refund = self._cancelled_paid_order_refund('pay_refund_endpoint_unknown')
        from .razorpay_services import RazorpayConflict, RazorpayUnavailable

        admin = APIClient()
        admin.force_authenticate(self.admin)
        url = reverse('admin-razorpay-refund-submit', kwargs={'refund_id': refund.pk})
        with patch('catalog.razorpay_views.submit_razorpay_refund', side_effect=RazorpayUnavailable):
            unknown = admin.post(url, {}, format='json')
        with patch('catalog.razorpay_views.submit_razorpay_refund', side_effect=RazorpayConflict):
            reconciliation = admin.post(url, {}, format='json')

        self.assertEqual(unknown.status_code, 503)
        self.assertIn('manual reconciliation is required', unknown.data['message'].lower())
        self.assertEqual(reconciliation.status_code, 409)
        self.assertIn('reconciliation', reconciliation.data['message'].lower())

    def test_razorpay_scoped_throttles_apply_without_throttling_webhooks(self):
        # DRF snapshots DEFAULT_THROTTLE_RATES on ScopedRateThrottle at import,
        # so exercise the configured limits rather than overriding the setting.
        rates = settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
        self.assertEqual(rates['razorpay_order_create'], '10/minute')
        self.assertEqual(rates['razorpay_payment_verify'], '20/minute')
        self.assertEqual(rates['razorpay_refund_submit'], '10/minute')
        caches = {
            'default': {
                'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                'LOCATION': f'razorpay-throttle-tests-{uuid4()}',
            },
        }
        customer_requests = (
            (self.client, reverse('customer-razorpay-order-create', kwargs={'order_id': 987654321}), {}, 404),
            (self.client, self.verify_url(), {
                'razorpay_order_id': 'order_missing',
                'razorpay_payment_id': 'pay_missing',
                'razorpay_signature': '0' * 64,
            }, 400),
        )
        admin = APIClient()
        admin.force_authenticate(self.admin)
        admin_url = reverse('admin-razorpay-refund-submit', kwargs={'refund_id': 987654321})
        with override_settings(CACHES=caches):
            cache.clear()

            for (client, url, data, expected_status), scope in zip(
                    customer_requests,
                    ('razorpay_order_create', 'razorpay_payment_verify')):
                limit = int(rates[scope].split('/')[0])
                for request_number in range(limit):
                    response = client.post(url, data, format='json')
                    self.assertEqual(response.status_code, expected_status, response.data)
                throttled = client.post(url, data, format='json')
                self.assertEqual(throttled.status_code, 429, throttled.data)

            for _ in range(int(rates['razorpay_refund_submit'].split('/')[0])):
                response = admin.post(admin_url, {}, format='json')
                self.assertEqual(response.status_code, 404, response.data)
            throttled = admin.post(admin_url, {}, format='json')
            self.assertEqual(throttled.status_code, 429, throttled.data)

        from .razorpay_views import RazorpayWebhookAPIView
        self.assertFalse(getattr(RazorpayWebhookAPIView, 'throttle_scope', None))

    def test_refund_processed_webhook_completes_matching_refund(self):
        record_verified_online_payment(
            order_id=self.order.pk, provider_reference='pay_refund_webhook',
            provider_event_id='evt_capture_for_refund', payment_attempt_id=self.attempt.pk,
        )
        self.order.refresh_from_db()
        self.order.transition_to(Order.Status.CANCELLED, actor=self.customer,
                                 reason='Customer cancellation', idempotency_key=uuid4())
        refund = Refund.objects.get(order=self.order)
        idempotency_key = uuid5(
            NAMESPACE_URL, f'idl:{PaymentProviderOperation.Type.CREATE_REFUND}:{refund.pk}',
        )
        op = PaymentProviderOperation.objects.create(
            operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
            refund=refund, idempotency_key=idempotency_key,
            request_fingerprint='a' * 64,
        )
        from .razorpay_services import _set_operation
        _set_operation(op, PaymentProviderOperation.Status.SUBMITTING, increment=True)
        _set_operation(op, PaymentProviderOperation.Status.SUCCEEDED,
                       reference='rfnd_webhook_1')
        payload = {'event': 'refund.processed', 'created_at': int(timezone.now().timestamp()),
                   'payload': {'refund': {'entity': {
                       'id': 'rfnd_webhook_1', 'payment_id': 'pay_refund_webhook',
                       'amount': 15000, 'currency': 'INR', 'status': 'processed',
                   }}}}
        response = self.webhook('evt_refund_processed', payload)
        self.assertEqual(response.status_code, 200, response.content)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.SUCCEEDED)
        self.assertEqual(refund.provider_refund_id, 'rfnd_webhook_1')
        self.assertIsNotNone(refund.completed_at)

    def _cancelled_paid_order_refund(self, capture_id):
        record_verified_online_payment(
            order_id=self.order.pk, provider_reference=capture_id,
            provider_event_id=f'evt-{capture_id}', payment_attempt_id=self.attempt.pk,
        )
        self.order.refresh_from_db()
        self.order.transition_to(
            Order.Status.CANCELLED, actor=self.customer,
            reason='Customer cancellation', idempotency_key=uuid4(),
        )
        return Refund.objects.get(order=self.order)

    def test_refund_retry_reuses_idempotency_key_and_identical_request(self):
        from .razorpay_services import RazorpayUnavailable, submit_razorpay_refund

        refund = self._cancelled_paid_order_refund('pay_retry_refund')
        provider_result = {
            'id': 'rfnd_retry_1', 'payment_id': 'pay_retry_refund',
            'amount': 15000, 'currency': 'INR', 'status': 'pending',
        }
        with patch('catalog.razorpay_provider.RazorpayClient.create_refund',
                   side_effect=[RazorpayTransportError, provider_result]) as submit:
            with self.assertRaises(RazorpayUnavailable):
                submit_razorpay_refund(refund_id=refund.pk)
            operation = PaymentProviderOperation.objects.get(refund=refund)
            self.assertEqual(operation.status, PaymentProviderOperation.Status.UNKNOWN)
            submit_razorpay_refund(refund_id=refund.pk)
        self.assertEqual(submit.call_count, 2)
        self.assertEqual(submit.call_args_list[0].args, submit.call_args_list[1].args)
        self.assertEqual(submit.call_args_list[0].kwargs, submit.call_args_list[1].kwargs)
        self.assertEqual(submit.call_args_list[0].args[3], operation.idempotency_key.hex)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.REQUESTED)
        self.assertIsNone(refund.completed_at)

    def test_failed_refund_fetch_records_failure_without_marking_operation_failed(self):
        from .razorpay_services import submit_razorpay_refund

        refund = self._cancelled_paid_order_refund('pay_fetched_refund_failure')
        provider_result = {
            'id': 'rfnd_fetch_failed', 'payment_id': 'pay_fetched_refund_failure',
            'amount': 15000, 'currency': 'INR', 'status': 'failed',
        }
        pending_result = {**provider_result, 'status': 'pending'}
        with patch('catalog.razorpay_provider.RazorpayClient.create_refund', return_value=pending_result):
            submit_razorpay_refund(refund_id=refund.pk)
        operation = PaymentProviderOperation.objects.get(refund=refund)
        with patch('catalog.razorpay_provider.RazorpayClient.fetch_refund', return_value=provider_result):
            submit_razorpay_refund(refund_id=refund.pk)
        refund.refresh_from_db()
        operation.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.FAILED)
        self.assertEqual(refund.provider_refund_id, 'rfnd_fetch_failed')
        self.assertEqual(operation.status, PaymentProviderOperation.Status.SUCCEEDED)

    def test_webhook_event_id_reuse_with_different_payload_is_rejected(self):
        first = self.webhook('evt_reused', self.payment_payload())
        changed = self.payment_payload(payment_id='pay_different')
        second = self.webhook('evt_reused', changed)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(RazorpayWebhookEvent.objects.filter(provider_event_id='evt_reused').count(), 1)

    def test_failed_webhook_processing_can_retry_without_partial_capture(self):
        self.attempt.provider_order_id = 'order_webhook_1'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        payload = self.payment_payload()
        original = record_verified_online_payment
        calls = {'count': 0}

        def fail_once(**kwargs):
            calls['count'] += 1
            if calls['count'] == 1:
                raise RuntimeError('temporary processing failure')
            return original(**kwargs)

        with patch('catalog.razorpay_services.record_verified_online_payment',
                   side_effect=fail_once) as record:
            first = self.webhook('evt_retryable', payload)
            event = RazorpayWebhookEvent.objects.get(provider_event_id='evt_retryable')
            self.assertEqual(event.status, RazorpayWebhookEvent.Status.FAILED)
            self.assertFalse(PaymentEvent.objects.filter(order=self.order).exists())
            second = self.webhook('evt_retryable', payload)
        event.refresh_from_db()
        self.assertEqual(first.status_code, 503)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(record.call_count, 2)
        self.assertEqual(event.status, RazorpayWebhookEvent.Status.PROCESSED)
        self.assertEqual(event.processing_attempt_count, 2)
        self.assertEqual(PaymentEvent.objects.filter(order=self.order).count(), 1)

    def test_business_conflict_requires_reconciliation_without_repeat_processing(self):
        self.attempt.provider_order_id = 'order_webhook_1'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        with patch('catalog.razorpay_services.record_verified_online_payment',
                   side_effect=ValidationError('capture conflicts with existing financial state')) as record:
            first = self.webhook('evt_conflict', self.payment_payload())
            second = self.webhook('evt_conflict', self.payment_payload())
        event = RazorpayWebhookEvent.objects.get(provider_event_id='evt_conflict')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(record.call_count, 1)
        self.assertEqual(event.status, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED)
        self.assertEqual(event.safe_error_code, 'business_validation_conflict')
        self.assertFalse(PaymentEvent.objects.filter(order=self.order).exists())

    def test_refund_failed_webhook_does_not_mark_success(self):
        record_verified_online_payment(
            order_id=self.order.pk, provider_reference='pay_refund_fail',
            provider_event_id='evt_capture_refund_fail', payment_attempt_id=self.attempt.pk,
        )
        self.order.refresh_from_db()
        self.order.transition_to(Order.Status.CANCELLED, actor=self.customer,
                                 reason='Customer cancellation', idempotency_key=uuid4())
        refund = Refund.objects.get(order=self.order)
        payload = {'event': 'refund.failed', 'payload': {'refund': {'entity': {
            'id': 'rfnd_failed_1', 'payment_id': 'pay_refund_fail',
            'amount': 15000, 'currency': 'INR', 'status': 'failed',
        }}}}
        response = self.webhook('evt_refund_failed', payload)
        self.assertEqual(response.status_code, 200, response.content)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.FAILED)
        self.assertEqual(refund.provider_refund_id, 'rfnd_failed_1')
        self.assertIsNone(refund.completed_at)
        self.assertNotEqual(refund.status, Refund.Status.SUCCEEDED)
        duplicate = self.webhook('evt_refund_failed', payload)
        self.assertEqual(duplicate.status_code, 200, duplicate.content)
        self.assertTrue(duplicate.json()['duplicate'])
        webhook_event = RazorpayWebhookEvent.objects.get(provider_event_id='evt_refund_failed')
        self.assertEqual(webhook_event.processing_attempt_count, 1)

    def test_out_of_order_failed_refund_webhook_does_not_downgrade_completed_refund(self):
        from .services import record_verified_refund_completion

        record_verified_online_payment(
            order_id=self.order.pk, provider_reference='pay_refund_out_of_order',
            provider_event_id='evt_capture_out_of_order', payment_attempt_id=self.attempt.pk,
        )
        self.order.refresh_from_db()
        self.order.transition_to(Order.Status.CANCELLED, actor=self.customer,
                                 reason='Customer cancellation', idempotency_key=uuid4())
        refund = Refund.objects.get(order=self.order)
        record_verified_refund_completion(
            refund_id=refund.pk, order_id=self.order.pk,
            payment_event_id=refund.payment_event_id,
            provider_refund_id='rfnd_out_of_order',
        )
        refund.refresh_from_db()
        completed_at = refund.completed_at
        payload = {'event': 'refund.failed', 'payload': {'refund': {'entity': {
            'id': 'rfnd_out_of_order', 'payment_id': 'pay_refund_out_of_order',
            'amount': 15000, 'currency': 'INR', 'status': 'failed',
        }}}}

        response = self.webhook('evt_refund_failed_after_success', payload)

        self.assertEqual(response.status_code, 200, response.content)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.SUCCEEDED)
        self.assertEqual(refund.completed_at, completed_at)
        webhook_event = RazorpayWebhookEvent.objects.get(
            provider_event_id='evt_refund_failed_after_success',
        )
        self.assertEqual(webhook_event.status, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED)


class RazorpayConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    @skipUnlessDBFeature('has_select_for_update')
    @override_settings(**TEST_SETTINGS)
    def test_concurrent_order_create_requests_submit_one_operation(self):
        customer = User.objects.create_user(username='rz-race', email='rz-race@example.com',
                                            password='SecurePass123!', role='customer')
        address = RazorpayIntegrationTests.address_for(customer)
        CommerceConfiguration.objects.get_or_create(pk=1, defaults={'shipping_amount_inclusive': Decimal('50.00')})
        category = Category.objects.create(name='Razorpay Concurrent')
        product = Product.objects.create(name='Concurrent product', price=Decimal('100.00'),
                                         category=category, stock_quantity=2,
                                         maximum_quantity_per_customer=2, is_published=True)
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        order = create_order_from_cart(customer=customer, delivery_address=address,
                                       payment_method=Order.PaymentMethod.RAZORPAY)
        started = Event()
        release = Event()
        calls = []

        def provider(amount, currency, receipt):
            calls.append(receipt)
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError('test release timed out')
            return {'id': 'order_race_1', 'amount': amount, 'currency': currency, 'receipt': receipt}

        def run():
            close_old_connections()
            try:
                try:
                    return create_razorpay_order(
                        order_id=order.pk, customer=User.objects.get(pk=customer.pk),
                    )
                except RazorpayConflict:
                    return 'in_progress'
            finally:
                close_old_connections()

        with patch('catalog.razorpay_provider.RazorpayClient.create_order', side_effect=provider):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(run)
                self.assertTrue(started.wait(timeout=5), 'first provider operation did not start')
                second = pool.submit(run)
                second_result = second.result(timeout=5)
                release.set()
                first_result = first.result(timeout=10)
                results = [first_result, second_result]
        self.assertEqual(PaymentProviderOperation.objects.filter(
            operation_type=PaymentProviderOperation.Type.CREATE_ORDER,
        ).count(), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sum(isinstance(x, dict) for x in results), 1)
        self.assertEqual(results.count('in_progress'), 1)

    @skipUnlessDBFeature('has_select_for_update')
    @override_settings(**TEST_SETTINGS)
    def test_concurrent_refund_submissions_share_one_provider_operation(self):
        customer = User.objects.create_user(username='rz-refund-race', email='rz-refund-race@example.com',
                                            password='SecurePass123!', role='customer')
        address = RazorpayIntegrationTests.address_for(customer)
        CommerceConfiguration.objects.get_or_create(
            pk=1, defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        category = Category.objects.create(name='Razorpay Refund Concurrent')
        product = Product.objects.create(name='Refund concurrent product', price=Decimal('100.00'),
                                         category=category, stock_quantity=2,
                                         maximum_quantity_per_customer=2, is_published=True)
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        order = create_order_from_cart(customer=customer, delivery_address=address,
                                       payment_method=Order.PaymentMethod.RAZORPAY)
        attempt = order.payment_attempts.get()
        record_verified_online_payment(
            order_id=order.pk, provider_reference='pay_refund_race',
            provider_event_id='evt_refund_race', payment_attempt_id=attempt.pk,
        )
        order.refresh_from_db()
        order.transition_to(Order.Status.CANCELLED, actor=customer,
                            reason='Customer cancellation', idempotency_key=uuid4())
        refund = Refund.objects.get(order=order)

        started = Event()
        release = Event()
        calls = []

        def provider(payment_id, amount, receipt, idempotency_key):
            calls.append((payment_id, amount, receipt, idempotency_key))
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError('test release timed out')
            return {'id': 'rfnd_race_1', 'payment_id': payment_id,
                    'amount': amount, 'currency': 'INR', 'status': 'pending'}

        def submit_in_thread():
            close_old_connections()
            try:
                from .razorpay_services import submit_razorpay_refund
                return submit_razorpay_refund(refund_id=refund.pk)
            finally:
                close_old_connections()

        from .razorpay_services import submit_razorpay_refund
        with patch('catalog.razorpay_provider.RazorpayClient.create_refund', side_effect=provider):
            with ThreadPoolExecutor(max_workers=1) as pool:
                first = pool.submit(submit_in_thread)
                self.assertTrue(started.wait(timeout=5), 'first provider operation did not start')
                with self.assertRaises(RazorpayConflict):
                    submit_razorpay_refund(refund_id=refund.pk)
                release.set()
                first.result(timeout=10)
        operation = PaymentProviderOperation.objects.get(refund=refund)
        self.assertEqual(len(calls), 1)
        self.assertEqual(operation.status, PaymentProviderOperation.Status.SUCCEEDED)
