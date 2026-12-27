import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event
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

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.category.models import Category
from apps.checkout.models import CheckoutIntent
from apps.checkout.services import create_order_from_cart
from apps.orders.models import CommerceConfiguration, Order
from apps.inventory.models import InventoryMovement
from apps.products.models import Product
from apps.payments.models import (
    PaymentAttempt, PaymentEvent, PaymentProviderOperation,
    RazorpayWebhookEvent, Refund,
)
from apps.payments.razorpay_provider import RazorpayTransportError
from apps.payments.razorpay_services import RazorpayConflict, create_razorpay_order
from apps.payments.services import (
    record_verified_online_payment, record_verified_refund_completion,
)
from apps.payments.tests.helpers import create_legacy_pending_order
from apps.wallet.models import Wallet, WalletHold, WalletTransaction
from apps.wallet.services import credit_wallet

TEST_SETTINGS = {
    'RAZORPAY_MODE': 'test',
    'RAZORPAY_KEY_ID': 'rzp_test_public',
    'RAZORPAY_KEY_SECRET': 'not-a-real-secret',
    'RAZORPAY_WEBHOOK_SECRET': 'not-a-real-webhook-secret',
}


def create_late_refund_reconciliation_case(order, attempt, suffix):
    provider_suffix = ''.join(
        character if character.isascii() and (character.isalnum() or character == '_') else '_'
        for character in suffix
    )
    payment_id = f'pay_reconcile_{provider_suffix}'
    refund_id = f'rfnd_reconcile_{provider_suffix}'
    expired_at = timezone.now()
    Order._base_manager.filter(pk=order.pk).update(
        status=Order.Status.EXPIRED,
        expired_at=expired_at,
        payment_status=Order.PaymentStatus.REFUND_PENDING,
        payment_verification_reference=payment_id,
        payment_verified_at=expired_at,
    )
    order.refresh_from_db()
    capture = PaymentEvent.objects.create(
        order=order,
        attempt=attempt,
        provider='razorpay',
        provider_event_id=f'evt_capture_reconcile_{suffix}',
        provider_capture_id=payment_id,
        amount=order.payable_total_inclusive,
        currency=order.currency,
        captured_at=expired_at,
        processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
    )
    refund = Refund.objects.create(
        order=order,
        payment_event=capture,
        provider='razorpay',
        amount=capture.amount,
        currency=capture.currency,
        reason_code=Refund.ReasonCode.LATE_CAPTURE,
    )
    operation_key = uuid5(
        NAMESPACE_URL,
        f'idl:{PaymentProviderOperation.Type.CREATE_REFUND}:{refund.pk}',
    )
    operation = PaymentProviderOperation.objects.create(
        operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
        refund=refund,
        idempotency_key=operation_key,
        request_fingerprint='b' * 64,
    )
    from apps.payments.razorpay_services import _set_operation
    _set_operation(operation, PaymentProviderOperation.Status.SUBMITTING, increment=True)
    _set_operation(
        operation, PaymentProviderOperation.Status.SUCCEEDED,
        reference=refund_id,
    )
    event = RazorpayWebhookEvent.objects.create(
        provider_event_id=f'evt_refund_reconcile_{suffix}',
        event_type='refund.processed',
        provider_payment_id=payment_id,
        provider_refund_id=refund_id,
        amount_paise=int(refund.amount * 100),
        currency='INR',
        occurred_at=expired_at,
        payload_fingerprint='c' * 64,
        status=RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
        safe_error_code='refund_processed_status_mismatch',
        order=order,
        attempt=attempt,
        payment_event=capture,
        refund=refund,
    )
    return {
        'order': order,
        'capture': capture,
        'refund': refund,
        'operation': operation,
        'event': event,
        'payment_id': payment_id,
        'refund_id': refund_id,
        'movements': list(InventoryMovement.objects.filter(order_item__order=order).order_by('pk')),
    }


def provider_refund_for_case(case, **overrides):
    result = {
        'id': case['refund_id'],
        'payment_id': case['payment_id'],
        'amount': int(case['refund'].amount * 100),
        'currency': 'INR',
        'status': 'processed',
    }
    result.update(overrides)
    return result


@override_settings(**TEST_SETTINGS)
class RazorpayIntegrationTests(TestCase):
    def setUp(self):
        cache.clear()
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
        self.order = create_legacy_pending_order(
            customer=self.customer, address=self.address, product=self.product,
            shipping=Decimal('50.00'),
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_order',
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_order') as create:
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_order',
                   side_effect=RazorpayTransportError), \
                patch('apps.payments.razorpay_provider.RazorpayClient.find_order_by_receipt') as lookup:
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_order', side_effect=RazorpayTransportError):
            self.client.post(self.create_url(), {}, format='json')
        with patch('apps.payments.razorpay_provider.RazorpayClient.find_order_by_receipt', return_value={'items': []}), \
                patch('apps.payments.razorpay_provider.RazorpayClient.create_order') as create:
            response = self.client.post(self.create_url(), {}, format='json')
        self.assertEqual(response.status_code, 409)
        create.assert_not_called()
        self.assertEqual(PaymentProviderOperation.objects.get().status,
                         PaymentProviderOperation.Status.RECONCILIATION_REQUIRED)

    def test_another_customers_order_is_not_visible_to_order_creation(self):
        other_address = self.address_for(self.other)
        other_cart = Cart.objects.create(customer=self.other)
        CartItem.objects.create(cart=other_cart, product=self.product, quantity=1)
        other_order = create_legacy_pending_order(
            customer=self.other, address=other_address, product=self.product,
            shipping=Decimal('50.00'),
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_payment', return_value=payment):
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_payment') as fetch:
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

    def refund_payload(self, kind, *, refund_id, payment_id, refund_amount=15000,
                       refund_status='processed', payment_amount=15000):
        return {
            'event': kind,
            'created_at': int(timezone.now().timestamp()),
            'contains': ['refund', 'payment'],
            'payload': {
                'refund': {'entity': {
                    'id': refund_id,
                    'entity': 'refund',
                    'payment_id': payment_id,
                    'amount': refund_amount,
                    'currency': 'INR',
                    'status': refund_status,
                }},
                'payment': {'entity': {
                    'id': payment_id,
                    'entity': 'payment',
                    'order_id': 'order_webhook_1',
                    'amount': payment_amount,
                    'currency': 'INR',
                    'status': 'captured',
                }},
            },
        }

    def link_refund_to_provider_operation(self, refund, provider_refund_id):
        idempotency_key = uuid5(
            NAMESPACE_URL, f'idl:{PaymentProviderOperation.Type.CREATE_REFUND}:{refund.pk}',
        )
        operation = PaymentProviderOperation.objects.create(
            operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
            refund=refund,
            idempotency_key=idempotency_key,
            request_fingerprint='a' * 64,
        )
        from apps.payments.razorpay_services import _set_operation
        _set_operation(operation, PaymentProviderOperation.Status.SUBMITTING, increment=True)
        _set_operation(
            operation, PaymentProviderOperation.Status.SUCCEEDED,
            reference=provider_refund_id,
        )
        return operation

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
        refund = self._cancelled_paid_order_refund('pay_refund_1')
        admin = APIClient()
        admin.force_authenticate(self.admin)
        response_body = {'id': 'rfnd_test_1', 'payment_id': 'pay_refund_1',
                         'amount': 15000, 'currency': 'INR', 'status': 'pending'}
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund', return_value=response_body) as submit, \
                patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund', return_value=response_body) as fetch:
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund', return_value=pending), \
                patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund', return_value=completed):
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
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund', return_value=failed):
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
        from apps.payments.razorpay_services import RazorpayConflict, RazorpayUnavailable

        admin = APIClient()
        admin.force_authenticate(self.admin)
        url = reverse('admin-razorpay-refund-submit', kwargs={'refund_id': refund.pk})
        with patch('apps.payments.razorpay_views.submit_razorpay_refund', side_effect=RazorpayUnavailable):
            unknown = admin.post(url, {}, format='json')
        with patch('apps.payments.razorpay_views.submit_razorpay_refund', side_effect=RazorpayConflict):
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

        from apps.payments.razorpay_views import RazorpayWebhookAPIView
        self.assertFalse(getattr(RazorpayWebhookAPIView, 'throttle_scope', None))

    def test_refund_processed_webhook_completes_matching_refund(self):
        refund = self._cancelled_paid_order_refund('pay_refund_webhook')
        self.link_refund_to_provider_operation(refund, 'rfnd_webhook_1')
        payload = self.refund_payload(
            'refund.processed', refund_id='rfnd_webhook_1',
            payment_id='pay_refund_webhook',
        )
        response = self.webhook('evt_refund_processed', payload)
        self.assertEqual(response.status_code, 200, response.content)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.SUCCEEDED)
        self.assertEqual(refund.provider_refund_id, 'rfnd_webhook_1')
        self.assertIsNotNone(refund.completed_at)
        duplicate = self.webhook('evt_refund_processed', payload)
        self.assertEqual(duplicate.status_code, 200, duplicate.content)
        self.assertTrue(duplicate.json()['duplicate'])
        self.assertEqual(Refund.objects.filter(pk=refund.pk).count(), 1)
        webhook_event = RazorpayWebhookEvent.objects.get(provider_event_id='evt_refund_processed')
        self.assertEqual(webhook_event.processing_attempt_count, 1)

    def test_partial_refund_amount_is_normalized_from_refund_entity(self):
        record_verified_online_payment(
            order_id=self.order.pk, provider_reference='pay_partial_refund_webhook',
            provider_event_id='evt_capture_partial_refund', payment_attempt_id=self.attempt.pk,
        )
        capture = PaymentEvent.objects.get(order=self.order)
        refund = Refund.objects.create(
            order=self.order,
            payment_event=capture,
            amount=Decimal('50.00'),
            currency='INR',
            reason_code=Refund.ReasonCode.LATE_CAPTURE,
        )
        self.link_refund_to_provider_operation(refund, 'rfnd_partial_webhook')
        payload = self.refund_payload(
            'refund.processed', refund_id='rfnd_partial_webhook',
            payment_id='pay_partial_refund_webhook', refund_amount=5000,
            payment_amount=15000,
        )

        response = self.webhook('evt_partial_refund_processed', payload)

        self.assertEqual(response.status_code, 200, response.content)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.SUCCEEDED)
        self.assertEqual(refund.amount, Decimal('50.00'))
        event = RazorpayWebhookEvent.objects.get(provider_event_id='evt_partial_refund_processed')
        self.assertEqual(event.amount_paise, 5000)

    def test_refund_webhook_with_malformed_refund_entity_is_reconciled_safely(self):
        payload = self.refund_payload(
            'refund.processed', refund_id='rfnd_malformed',
            payment_id='pay_malformed_refund',
        )
        payload['payload']['refund']['entity'] = 'malformed'

        response = self.webhook('evt_malformed_refund', payload)

        self.assertEqual(response.status_code, 200, response.content)
        event = RazorpayWebhookEvent.objects.get(provider_event_id='evt_malformed_refund')
        self.assertEqual(event.status, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED)
        self.assertEqual(event.safe_error_code, 'refund_request_not_found')
        self.assertEqual(event.provider_payment_id, '')
        self.assertEqual(event.provider_refund_id, '')
        self.assertIsNone(event.amount_paise)
        self.assertFalse(PaymentEvent.objects.filter(order=self.order).exists())
        self.assertFalse(Refund.objects.filter(order=self.order).exists())

    def _reconciliation_case(self, suffix='basic'):
        return create_late_refund_reconciliation_case(self.order, self.attempt, suffix)

    def _reconcile_as_admin(self, refund_id):
        admin = APIClient()
        admin.force_authenticate(self.admin)
        return admin.post(
            reverse('admin-razorpay-refund-reconcile', kwargs={'refund_id': refund_id}),
            {}, format='json',
        )

    def _assert_reconciliation_failure_preserves_case(self, case, response):
        self.assertEqual(response.status_code, 409, response.data)
        case['refund'].refresh_from_db()
        case['event'].refresh_from_db()
        case['order'].refresh_from_db()
        case['capture'].refresh_from_db()
        case['operation'].refresh_from_db()
        self.assertEqual(case['refund'].status, Refund.Status.REQUESTED)
        self.assertEqual(case['event'].status, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED)
        self.assertEqual(case['event'].safe_error_code, 'refund_processed_status_mismatch')
        self.assertEqual(case['order'].status, Order.Status.EXPIRED)
        self.assertEqual(case['order'].payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(case['capture'].processing_status, PaymentEvent.ProcessingStatus.REFUND_PENDING)
        self.assertEqual(case['operation'].status, PaymentProviderOperation.Status.SUCCEEDED)

    def test_admin_reconciliation_fetches_existing_refund_and_preserves_inventory(self):
        case = self._reconciliation_case()
        before_order = (case['order'].status, case['order'].payment_status)
        before_capture = case['capture'].processing_status
        before_movements = list(InventoryMovement.objects.filter(
            order_item__order=case['order'],
        ).order_by('pk').values_list(
            'pk', 'movement_type', 'quantity', 'physical_delta', 'reserved_delta',
            'quarantined_delta', 'non_saleable_delta',
        ))
        self.assertEqual(before_order, (Order.Status.EXPIRED, Order.PaymentStatus.REFUND_PENDING))
        self.assertEqual(before_capture, PaymentEvent.ProcessingStatus.REFUND_PENDING)
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_refund_for_case(case)) as fetch, \
                patch('apps.payments.razorpay_provider.RazorpayClient.create_refund') as create:
            response = self._reconcile_as_admin(case['refund'].pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['refund']['status'], Refund.Status.SUCCEEDED)
        self.assertEqual(response.data['webhook_event']['status'], RazorpayWebhookEvent.Status.PROCESSED)
        fetch.assert_called_once_with(case['refund_id'])
        create.assert_not_called()
        case['refund'].refresh_from_db()
        case['event'].refresh_from_db()
        case['operation'].refresh_from_db()
        case['order'].refresh_from_db()
        case['capture'].refresh_from_db()
        self.assertEqual(case['refund'].status, Refund.Status.SUCCEEDED)
        self.assertEqual(case['refund'].provider_refund_id, case['refund_id'])
        self.assertIsNotNone(case['refund'].completed_at)
        self.assertEqual(case['event'].status, RazorpayWebhookEvent.Status.PROCESSED)
        self.assertEqual(case['event'].safe_error_code, '')
        self.assertEqual(case['event'].payload_fingerprint, 'c' * 64)
        self.assertEqual(case['event'].order_id, case['order'].pk)
        self.assertEqual(case['event'].payment_event_id, case['capture'].pk)
        self.assertEqual(case['event'].refund_id, case['refund'].pk)
        self.assertEqual(case['operation'].status, PaymentProviderOperation.Status.SUCCEEDED)
        self.assertEqual(case['operation'].provider_reference_id, case['refund_id'])
        self.assertEqual((case['order'].status, case['order'].payment_status), before_order)
        self.assertEqual(case['capture'].processing_status, before_capture)
        self.assertEqual(list(InventoryMovement.objects.filter(
            order_item__order=case['order'],
        ).order_by('pk').values_list(
            'pk', 'movement_type', 'quantity', 'physical_delta', 'reserved_delta',
            'quarantined_delta', 'non_saleable_delta',
        )), before_movements)

    def test_admin_reconciliation_rejects_provider_refund_id_mismatch(self):
        case = self._reconciliation_case('id-mismatch')
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_refund_for_case(case, id='rfnd_other')) as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_called_once_with(case['refund_id'])
        self._assert_reconciliation_failure_preserves_case(case, response)

    def test_admin_reconciliation_rejects_provider_payment_id_mismatch(self):
        case = self._reconciliation_case('payment-mismatch')
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_refund_for_case(case, payment_id='pay_other')) as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_called_once_with(case['refund_id'])
        self._assert_reconciliation_failure_preserves_case(case, response)

    def test_admin_reconciliation_rejects_provider_amount_mismatch(self):
        case = self._reconciliation_case('amount-mismatch')
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_refund_for_case(case, amount=123)) as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_called_once_with(case['refund_id'])
        self._assert_reconciliation_failure_preserves_case(case, response)

    def test_admin_reconciliation_rejects_provider_currency_mismatch(self):
        case = self._reconciliation_case('currency-mismatch')
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_refund_for_case(case, currency='USD')) as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_called_once_with(case['refund_id'])
        self._assert_reconciliation_failure_preserves_case(case, response)

    def test_admin_reconciliation_requires_processed_provider_status(self):
        case = self._reconciliation_case('status-mismatch')
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_refund_for_case(case, status='pending')) as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_called_once_with(case['refund_id'])
        self._assert_reconciliation_failure_preserves_case(case, response)

    def test_admin_reconciliation_rejects_wrong_webhook_type_before_fetch(self):
        case = self._reconciliation_case('wrong-event-type')
        case['event'].event_type = 'refund.failed'
        case['event'].save(update_fields={'event_type'})
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund') as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_not_called()
        self._assert_reconciliation_failure_preserves_case(case, response)

    def test_admin_reconciliation_rejects_webhook_refund_association_mismatch(self):
        case = self._reconciliation_case('association-mismatch')
        other_refund = Refund.objects.create(
            order=case['order'], payment_event=case['capture'], amount=Decimal('1.00'),
            currency='INR', reason_code=Refund.ReasonCode.LATE_CAPTURE,
        )
        case['event'].refund = other_refund
        case['event'].save(update_fields={'refund'})
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund') as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_not_called()
        self._assert_reconciliation_failure_preserves_case(case, response)

    def test_admin_reconciliation_duplicate_and_completed_refund_are_idempotent(self):
        case = self._reconciliation_case('idempotent')
        provider_result = provider_refund_for_case(case)
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_result) as fetch, \
                patch('apps.payments.razorpay_provider.RazorpayClient.create_refund') as create:
            first = self._reconcile_as_admin(case['refund'].pk)
            case['refund'].refresh_from_db()
            completed_at = case['refund'].completed_at
            event = RazorpayWebhookEvent.objects.get(pk=case['event'].pk)
            processed_at = event.processed_at
            second = self._reconcile_as_admin(case['refund'].pk)
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(fetch.call_count, 2)
        create.assert_not_called()
        case['refund'].refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(case['refund'].status, Refund.Status.SUCCEEDED)
        self.assertEqual(case['refund'].completed_at, completed_at)
        self.assertEqual(event.status, RazorpayWebhookEvent.Status.PROCESSED)
        self.assertEqual(event.processed_at, processed_at)
        self.assertEqual(Refund.objects.filter(payment_event=case['capture']).count(), 1)

    def test_admin_reconciliation_resolves_event_for_already_completed_refund(self):
        case = self._reconciliation_case('already-completed')
        record_verified_refund_completion(
            refund_id=case['refund'].pk,
            order_id=case['order'].pk,
            payment_event_id=case['capture'].pk,
            provider_refund_id=case['refund_id'],
        )
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   return_value=provider_refund_for_case(case)) as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        self.assertEqual(response.status_code, 200, response.data)
        fetch.assert_called_once_with(case['refund_id'])
        case['event'].refresh_from_db()
        self.assertEqual(case['event'].status, RazorpayWebhookEvent.Status.PROCESSED)
        case['refund'].refresh_from_db()
        case['order'].refresh_from_db()
        case['capture'].refresh_from_db()
        self.assertEqual(case['refund'].status, Refund.Status.SUCCEEDED)
        self.assertEqual(case['refund'].provider_refund_id, case['refund_id'])
        self.assertEqual(case['order'].status, Order.Status.EXPIRED)
        self.assertEqual(case['order'].payment_status, Order.PaymentStatus.REFUND_PENDING)
        self.assertEqual(case['capture'].processing_status, PaymentEvent.ProcessingStatus.REFUND_PENDING)

    def test_admin_reconciliation_timeout_preserves_records(self):
        case = self._reconciliation_case('timeout')
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund',
                   side_effect=RazorpayTransportError) as fetch:
            response = self._reconcile_as_admin(case['refund'].pk)
        fetch.assert_called_once_with(case['refund_id'])
        self.assertEqual(response.status_code, 503, response.data)
        case['refund'].refresh_from_db()
        case['event'].refresh_from_db()
        self.assertEqual(case['refund'].status, Refund.Status.REQUESTED)
        self.assertEqual(case['event'].status, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED)

    def test_reconciliation_endpoint_is_admin_only(self):
        case = self._reconciliation_case('permissions')
        url = reverse('admin-razorpay-refund-reconcile', kwargs={'refund_id': case['refund'].pk})
        customer = APIClient()
        customer.force_authenticate(self.customer)
        self.assertEqual(customer.post(url, {}, format='json').status_code, 403)
        self.assertEqual(APIClient().post(url, {}, format='json').status_code, 401)

    def _cancelled_paid_order_refund(self, capture_id):
        record_verified_online_payment(
            order_id=self.order.pk, provider_reference=capture_id,
            provider_event_id=f'evt-{capture_id}', payment_attempt_id=self.attempt.pk,
        )
        capture = PaymentEvent.objects.get(order=self.order, provider_capture_id=capture_id)
        # These tests exercise provider refunds allocated before cancellation;
        # use the unchanged Admin-reviewed cancellation path for that setup.
        refund = Refund.objects.create(
            order=self.order,
            payment_event=capture,
            amount=capture.amount,
            currency=capture.currency,
            reason_code=Refund.ReasonCode.ORDER_CANCELLED,
            reason='Existing provider refund allocation for this test scenario.',
            requested_by=self.customer,
        )
        self.order.refresh_from_db()
        self.order.transition_to(
            Order.Status.CANCELLED, actor=self.admin,
            reason='Admin cancellation for provider-refund test setup', idempotency_key=uuid4(),
        )
        return refund

    def test_refund_retry_reuses_idempotency_key_and_identical_request(self):
        from apps.payments.razorpay_services import RazorpayUnavailable, submit_razorpay_refund

        refund = self._cancelled_paid_order_refund('pay_retry_refund')
        provider_result = {
            'id': 'rfnd_retry_1', 'payment_id': 'pay_retry_refund',
            'amount': 15000, 'currency': 'INR', 'status': 'pending',
        }
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund',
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
        from apps.payments.razorpay_services import submit_razorpay_refund

        refund = self._cancelled_paid_order_refund('pay_fetched_refund_failure')
        provider_result = {
            'id': 'rfnd_fetch_failed', 'payment_id': 'pay_fetched_refund_failure',
            'amount': 15000, 'currency': 'INR', 'status': 'failed',
        }
        pending_result = {**provider_result, 'status': 'pending'}
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund', return_value=pending_result):
            submit_razorpay_refund(refund_id=refund.pk)
        operation = PaymentProviderOperation.objects.get(refund=refund)
        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund', return_value=provider_result):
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

        with patch('apps.payments.razorpay_services.record_verified_online_payment',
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
        with patch('apps.payments.razorpay_services.record_verified_online_payment',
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
        refund = self._cancelled_paid_order_refund('pay_refund_fail')
        payload = self.refund_payload(
            'refund.failed', refund_id='rfnd_failed_1',
            payment_id='pay_refund_fail', refund_status='failed',
        )
        self.link_refund_to_provider_operation(refund, 'rfnd_failed_1')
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
        from apps.payments.services import record_verified_refund_completion

        refund = self._cancelled_paid_order_refund('pay_refund_out_of_order')
        record_verified_refund_completion(
            refund_id=refund.pk, order_id=self.order.pk,
            payment_event_id=refund.payment_event_id,
            provider_refund_id='rfnd_out_of_order',
        )
        refund.refresh_from_db()
        completed_at = refund.completed_at
        payload = self.refund_payload(
            'refund.failed', refund_id='rfnd_out_of_order',
            payment_id='pay_refund_out_of_order', refund_status='failed',
        )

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
        order = create_legacy_pending_order(
            customer=customer, address=address, product=product,
            shipping=Decimal('50.00'),
        )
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

        with patch('apps.payments.razorpay_provider.RazorpayClient.create_order', side_effect=provider):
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
        admin = User.objects.create_user(
            username='rz-refund-race-admin', email='rz-refund-race-admin@example.com',
            password='SecurePass123!', role='admin',
        )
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
        order = create_legacy_pending_order(
            customer=customer, address=address, product=product,
            shipping=Decimal('50.00'),
        )
        attempt = order.payment_attempts.get()
        record_verified_online_payment(
            order_id=order.pk, provider_reference='pay_refund_race',
            provider_event_id='evt_refund_race', payment_attempt_id=attempt.pk,
        )
        capture = PaymentEvent.objects.get(order=order, provider_capture_id='pay_refund_race')
        refund = Refund.objects.create(
            order=order,
            payment_event=capture,
            amount=capture.amount,
            currency=capture.currency,
            reason_code=Refund.ReasonCode.ORDER_CANCELLED,
            reason='Existing provider allocation for concurrent retry test.',
            requested_by=customer,
        )
        order.refresh_from_db()
        order.transition_to(
            Order.Status.CANCELLED,
            actor=admin,
            reason='Admin cancellation',
            idempotency_key=uuid4(),
        )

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
                from apps.payments.razorpay_services import submit_razorpay_refund
                return submit_razorpay_refund(refund_id=refund.pk)
            finally:
                close_old_connections()

        from apps.payments.razorpay_services import submit_razorpay_refund
        with patch('apps.payments.razorpay_provider.RazorpayClient.create_refund', side_effect=provider):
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

    @skipUnlessDBFeature('has_select_for_update')
    @override_settings(**TEST_SETTINGS)
    def test_concurrent_refund_reconciliation_completes_once(self):
        customer = User.objects.create_user(
            username='rz-reconcile-race-customer', email='rz-reconcile-race-customer@example.com',
            password='SecurePass123!', role='customer',
        )
        admin_user = User.objects.create_user(
            username='rz-reconcile-race-admin', email='rz-reconcile-race-admin@example.com',
            password='SecurePass123!', role='admin',
        )
        address = RazorpayIntegrationTests.address_for(customer)
        CommerceConfiguration.objects.get_or_create(
            pk=1, defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        category = Category.objects.create(name='Razorpay Reconciliation Concurrent')
        product = Product.objects.create(
            name='Reconciliation concurrent product', price=Decimal('100.00'),
            category=category, stock_quantity=2,
            maximum_quantity_per_customer=2, is_published=True,
        )
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=1)
        order = create_legacy_pending_order(
            customer=customer, address=address, product=product,
            shipping=Decimal('50.00'),
        )
        case = create_late_refund_reconciliation_case(
            order, order.payment_attempts.get(), 'concurrent',
        )
        fetch_barrier = Barrier(2)
        fetches = []

        def fetch(refund_id):
            fetches.append(refund_id)
            fetch_barrier.wait(timeout=10)
            return provider_refund_for_case(case)

        def reconcile():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=admin_user.pk))
                return client.post(
                    reverse('admin-razorpay-refund-reconcile', kwargs={'refund_id': case['refund'].pk}),
                    {}, format='json',
                )
            finally:
                close_old_connections()

        with patch('apps.payments.razorpay_provider.RazorpayClient.fetch_refund', side_effect=fetch) as provider_fetch, \
                patch('apps.payments.razorpay_provider.RazorpayClient.create_refund') as create:
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = [pool.submit(reconcile) for _ in range(2)]
                results = [future.result(timeout=20) for future in responses]

        self.assertEqual(len(fetches), 2)
        self.assertEqual(provider_fetch.call_count, 2)
        create.assert_not_called()
        self.assertTrue(all(response.status_code == 200 for response in results),
                        [response.data for response in results])
        self.assertEqual(Refund.objects.filter(pk=case['refund'].pk, status=Refund.Status.SUCCEEDED).count(), 1)
        self.assertEqual(RazorpayWebhookEvent.objects.filter(
            pk=case['event'].pk, status=RazorpayWebhookEvent.Status.PROCESSED,
        ).count(), 1)


@override_settings(**TEST_SETTINGS)
class UnpaidCheckoutIntentWebhookTests(TestCase):
    webhook = RazorpayIntegrationTests.webhook

    def setUp(self):
        cache.clear()
        self.customer = RazorpayIntegrationTests.user('intent-webhook-customer', 'customer')
        self.address = RazorpayIntegrationTests.address_for(self.customer)
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        category = Category.objects.create(name='Intent Webhook Category')
        self.product = Product.objects.create(
            name='Intent Webhook Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        # Product creation records its opening stock as one initial_stock movement.
        self.initial_movement_count = InventoryMovement.objects.count()
        self.wallet_credit = Decimal('100.00')
        self.wallet_hold_amount = Decimal('40.00')
        credit_wallet(
            customer=self.customer,
            amount=self.wallet_credit,
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='intent-webhook-wallet-seed',
        )
        self.wallet = Wallet.objects.get(customer=self.customer)
        self.cart = Cart.objects.create(customer=self.customer)
        self.cart_item = CartItem.objects.create(cart=self.cart, product=self.product, quantity=1)
        self.intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            wallet_amount_inclusive=self.wallet_hold_amount,
            idempotency_key=uuid4(),
        )
        self.attempt = PaymentAttempt.objects.get(checkout_intent=self.intent)
        self.attempt.provider_order_id = f'order_intent_webhook_{self.intent.pk}'
        self.attempt.save(update_fields={'provider_order_id', 'updated_at'})
        self.hold = WalletHold.objects.get(checkout_intent=self.intent)
        self.client = APIClient()

    def intent_payment_payload(self, kind='payment.captured', *, payment_id='pay_intent_webhook_1'):
        status = 'captured' if kind.endswith('captured') else 'failed'
        return {'event': kind, 'payload': {'payment': {'entity': {
            'id': payment_id,
            'order_id': self.attempt.provider_order_id,
            'status': status,
            'amount': int(self.intent.razorpay_amount_inclusive * 100),
            'currency': self.attempt.currency,
            'created_at': int(timezone.now().timestamp()),
        }}}}

    def test_payment_failed_webhook_on_unpaid_intent_preserves_cart_stock_wallet_and_intent(self):
        payload = self.intent_payment_payload('payment.failed', payment_id='pay_intent_fail_1')
        first = self.webhook('evt_intent_fail_1', payload)
        duplicate = self.webhook('evt_intent_fail_1', payload)

        self.assertEqual(first.status_code, 200, first.content)
        self.assertFalse(first.json()['duplicate'])
        self.assertEqual(duplicate.status_code, 200, duplicate.content)
        self.assertTrue(duplicate.json()['duplicate'])
        self.assertEqual(
            RazorpayWebhookEvent.objects.filter(provider_event_id='evt_intent_fail_1').count(), 1,
        )

        self.attempt.refresh_from_db()
        self.intent.refresh_from_db()
        self.hold.refresh_from_db()
        self.wallet.refresh_from_db()
        self.product.refresh_from_db()

        self.assertEqual(self.attempt.status, PaymentAttempt.Status.FAILED)
        self.assertEqual(self.intent.status, CheckoutIntent.Status.ACTIVE)
        self.assertIsNone(self.intent.resolved_at)
        self.assertEqual(self.hold.status, WalletHold.Status.ACTIVE)
        self.assertIsNone(self.hold.resolved_at)
        self.assertEqual(self.wallet.balance, self.wallet_credit)
        self.assertEqual(
            list(self.cart.items.values_list('product_id', 'quantity')),
            [(self.product.pk, 1)],
        )
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(PaymentEvent.objects.count(), 0)
        self.assertEqual(InventoryMovement.objects.count(), self.initial_movement_count)
        self.assertFalse(
            InventoryMovement.objects.filter(movement_type=InventoryMovement.Type.SALE_COMMIT).exists(),
        )

    def test_invalid_signature_payment_failed_webhook_leaves_unpaid_intent_unchanged(self):
        payload = self.intent_payment_payload('payment.failed', payment_id='pay_intent_fail_bad_sig')
        response = self.webhook('evt_intent_fail_bad_sig', payload, signature='0' * 64)

        self.assertEqual(response.status_code, 400)
        self.assertFalse(
            RazorpayWebhookEvent.objects.filter(provider_event_id='evt_intent_fail_bad_sig').exists(),
        )

        self.attempt.refresh_from_db()
        self.intent.refresh_from_db()
        self.hold.refresh_from_db()
        self.wallet.refresh_from_db()
        self.product.refresh_from_db()

        self.assertEqual(self.attempt.status, PaymentAttempt.Status.PENDING)
        self.assertEqual(self.intent.status, CheckoutIntent.Status.ACTIVE)
        self.assertIsNone(self.intent.resolved_at)
        self.assertEqual(self.hold.status, WalletHold.Status.ACTIVE)
        self.assertIsNone(self.hold.resolved_at)
        self.assertEqual(self.wallet.balance, self.wallet_credit)
        self.assertEqual(
            list(self.cart.items.values_list('product_id', 'quantity')),
            [(self.product.pk, 1)],
        )
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(PaymentEvent.objects.count(), 0)
        self.assertEqual(InventoryMovement.objects.count(), self.initial_movement_count)
        self.assertFalse(
            InventoryMovement.objects.filter(movement_type=InventoryMovement.Type.SALE_COMMIT).exists(),
        )

    def test_payment_captured_after_failed_attempt_on_unpaid_intent_fulfils_once(self):
        failed_payload = self.intent_payment_payload('payment.failed', payment_id='pay_intent_fail_then_ok')
        captured_payload = self.intent_payment_payload('payment.captured', payment_id='pay_intent_captured_ok')

        failed_response = self.webhook('evt_intent_fail_before_capture', failed_payload)
        self.assertEqual(failed_response.status_code, 200, failed_response.content)
        self.assertFalse(failed_response.json()['duplicate'])
        self.attempt.refresh_from_db()
        self.assertEqual(self.attempt.status, PaymentAttempt.Status.FAILED)

        capture_response = self.webhook('evt_intent_capture_after_fail', captured_payload)
        duplicate_capture = self.webhook('evt_intent_capture_after_fail', captured_payload)

        self.assertEqual(capture_response.status_code, 200, capture_response.content)
        self.assertFalse(capture_response.json()['duplicate'])
        self.assertEqual(duplicate_capture.status_code, 200, duplicate_capture.content)
        self.assertTrue(duplicate_capture.json()['duplicate'])

        self.attempt.refresh_from_db()
        self.intent.refresh_from_db()
        self.hold.refresh_from_db()
        self.wallet.refresh_from_db()
        self.product.refresh_from_db()

        self.assertEqual(self.intent.status, CheckoutIntent.Status.FULFILLED)
        self.assertIsNotNone(self.intent.resolved_at)
        self.assertEqual(self.attempt.status, PaymentAttempt.Status.CAPTURED)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(PaymentEvent.objects.count(), 1)
        self.assertEqual(self.product.stock_quantity, 4)
        self.assertEqual(InventoryMovement.objects.count(), self.initial_movement_count + 1)
        self.assertEqual(
            InventoryMovement.objects.filter(movement_type=InventoryMovement.Type.SALE_COMMIT).count(), 1,
        )
        self.assertEqual(self.hold.status, WalletHold.Status.CONSUMED)
        self.assertIsNotNone(self.hold.resolved_at)
        self.assertEqual(self.wallet.balance, self.wallet_credit - self.wallet_hold_amount)
        self.assertFalse(self.cart.items.exists())
        self.assertEqual(
            RazorpayWebhookEvent.objects.filter(provider_event_id='evt_intent_capture_after_fail').count(), 1,
        )
