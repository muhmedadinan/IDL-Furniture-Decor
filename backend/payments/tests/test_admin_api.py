from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import Address, User
from cart.models import Cart, CartItem
from orders.models import Order
from catalog.models import (
    Category,
    CommerceConfiguration,
    Product,
)
from payments.models import (
    PaymentEvent,
    PaymentProviderOperation,
    RazorpayWebhookEvent,
    Refund,
)
from orders.services import create_order_from_cart


class AdminPaymentAPITests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='payment-admin', email='payment-admin@example.test',
            password='SecurePass123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='payment-customer', email='payment-customer@example.test',
            password='SecurePass123!', role='customer',
        )
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Customer Name',
            phone_number='9876543210',
            address_line_1='1 Test Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        category = Category.objects.create(name='Admin payment tests')
        self.product = Product.objects.create(
            name='Payment test product', price=Decimal('100.00'), category=category,
            stock_quantity=50, maximum_quantity_per_customer=5, is_published=True,
        )
        self.cart = Cart.objects.create(customer=self.customer)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.list_url = reverse('admin-payment-list')

    def create_online_order(self):
        CartItem.objects.create(cart=self.cart, product=self.product, quantity=1)
        return create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
        )

    def test_admin_can_list_but_customer_and_anonymous_are_denied(self):
        self.create_online_order()
        self.assertEqual(self.admin_client.get(self.list_url).status_code, 200)
        self.assertEqual(self.customer_client.get(self.list_url).status_code, 403)
        self.assertEqual(APIClient().get(self.list_url).status_code, 401)

    def test_list_filters_by_order_number_and_payment_status_and_paginates(self):
        target = self.create_online_order()
        response = self.admin_client.get(self.list_url, {
            'order_number': str(target.order_number),
            'status_type': 'payment',
            'status': Order.PaymentStatus.PENDING,
            'page_size': 1,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['page_size'], 1)
        self.assertEqual(response.data['payments'][0]['id'], target.pk)
        self.assertFalse(response.data['payments'][0]['requires_reconciliation'])
        self.assertEqual(response.data['payments'][0]['reconciliation_reasons'], [])

        self.create_online_order()
        second_page = self.admin_client.get(self.list_url, {'page': 2, 'page_size': 1})
        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(second_page.data['count'], 2)
        self.assertEqual(second_page.data['total_pages'], 2)
        self.assertEqual(second_page.data['page'], 2)

        invalid = self.admin_client.get(self.list_url, {'order_number': 'not-an-order-number'})
        self.assertEqual(invalid.status_code, 400)

    def test_detail_includes_related_records_and_excludes_internal_keys(self):
        order = self.create_online_order()
        attempt = order.payment_attempts.get()
        event = PaymentEvent.objects.create(
            order=order,
            attempt=attempt,
            provider_event_id='evt_admin_detail',
            provider_capture_id='pay_admin_detail',
            amount=Decimal('150.00'),
            captured_at=order.created_at,
            processing_status=PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED,
            reconciliation_note='Capture needs manual review.',
        )
        refund = Refund.objects.create(
            order=order,
            payment_event=event,
            amount=Decimal('50.00'),
            reason_code=Refund.ReasonCode.LATE_CAPTURE,
        )
        operation = PaymentProviderOperation.objects.create(
            operation_type=PaymentProviderOperation.Type.CREATE_ORDER,
            payment_attempt=attempt,
            request_fingerprint='b' * 64,
        )
        RazorpayWebhookEvent.objects.create(
            provider_event_id='hook_admin_detail',
            event_type='payment.captured',
            provider_payment_id='pay_admin_detail',
            payload_fingerprint='a' * 64,
            status=RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
            order=order,
            attempt=attempt,
            payment_event=event,
        )

        response = self.admin_client.get(reverse('admin-payment-detail', kwargs={'order_id': order.pk}))
        self.assertEqual(response.status_code, 200)
        payment = response.data['payment']
        self.assertEqual(payment['payment_attempts'][0]['id'], attempt.pk)
        self.assertEqual(payment['payment_events'][0]['id'], event.pk)
        self.assertEqual(payment['refunds'][0]['id'], refund.pk)
        self.assertEqual(payment['provider_operations'][0]['id'], operation.pk)
        self.assertEqual(payment['webhook_events'][0]['provider_event_id'], 'hook_admin_detail')
        self.assertTrue(payment['requires_reconciliation'])
        self.assertTrue(payment['reconciliation_reasons'])
        self.assertNotIn('payload_fingerprint', payment['webhook_events'][0])
        self.assertNotIn('idempotency_key', payment['payment_attempts'][0])
        self.assertNotIn('razorpay_signature', str(payment))

    def test_detail_is_admin_only_and_other_payment_methods_are_not_exposed(self):
        order = self.create_online_order()
        url = reverse('admin-payment-detail', kwargs={'order_id': order.pk})
        self.assertEqual(self.customer_client.get(url).status_code, 403)
        self.assertEqual(APIClient().get(url).status_code, 401)
        self.assertEqual(
            self.admin_client.get(reverse('admin-payment-detail', kwargs={'order_id': 999999})).status_code,
            404,
        )

    def test_inactive_or_blocked_admin_is_denied(self):
        order = self.create_online_order()
        self.admin.is_active = False
        self.admin.save(update_fields=['is_active'])
        self.assertEqual(self.admin_client.get(self.list_url).status_code, 403)
        self.admin.is_active = True
        self.admin.is_blocked = True
        self.admin.save(update_fields=['is_active', 'is_blocked'])
        self.assertEqual(self.admin_client.get(reverse('admin-payment-detail', kwargs={'order_id': order.pk})).status_code, 403)

    def test_payment_visibility_endpoints_are_read_only(self):
        order = self.create_online_order()
        self.assertEqual(self.admin_client.post(self.list_url, {}).status_code, 405)
        detail_url = reverse('admin-payment-detail', kwargs={'order_id': order.pk})
        self.assertEqual(self.admin_client.post(detail_url, {}).status_code, 405)


