from decimal import Decimal
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.category.models import Category
from apps.checkout.services import create_order_from_cart
from apps.orders.models import Order, OrderItem, OrderStatusHistory
from apps.products.models import (
    CommerceConfiguration,
    Product,
)
from apps.products.pricing import calculate_product_price
from apps.products.services import _snapshots
from apps.wallet.models import WalletTransaction
from apps.wallet.services import credit_wallet
from apps.payments.models import (
    PaymentEvent,
    PaymentProviderOperation,
    RazorpayWebhookEvent,
    Refund,
)
from apps.payments.tests.helpers import create_legacy_pending_order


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
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.list_url = reverse('admin-payment-list')

    def create_online_order(self):
        return create_legacy_pending_order(
            customer=self.customer,
            address=self.address,
            product=self.product,
            quantity=1,
            shipping=Decimal('50.00'),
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

    def create_cod_order(self, *, target_status=Order.Status.CONFIRMED, address=None):
        delivery_address = address or self.address
        price = calculate_product_price(self.product.price, self.product.discount_percentage)
        shipping = Decimal('50.00')
        order = Order(
            customer=self.customer,
            delivery_address=delivery_address,
            **_snapshots(self.customer, delivery_address),
            status=Order.Status.CONFIRMED,
            payment_method=Order.PaymentMethod.COD,
            payment_status=Order.PaymentStatus.PENDING,
            items_subtotal_inclusive=price.selling_price,
            shipping_amount_inclusive=shipping,
            payable_total_inclusive=price.selling_price + shipping,
            confirmed_at=timezone.now(),
        )
        order._cod_snapshot_creation_authorized = True
        order._defer_creation_history = True
        order.save()
        OrderItem.objects.create(
            order=order,
            product=self.product,
            product_name_snapshot=self.product.name,
            original_unit_price_inclusive=price.original_price,
            discount_percentage_snapshot=price.discount_percentage,
            unit_price_inclusive=price.selling_price,
            quantity=1,
            line_total_inclusive=price.selling_price,
        )
        history = OrderStatusHistory(
            order=order,
            previous_status=None,
            new_status=Order.Status.CONFIRMED,
            actor=self.customer,
            actor_type=OrderStatusHistory.ActorType.CUSTOMER,
            reason_code='cod_fixture',
            reason='COD test fixture.',
            idempotency_key=uuid4(),
        )
        history._order_transition_authorized = True
        history.save()

        if target_status == Order.Status.CANCELLED:
            order = order.transition_to(
                Order.Status.CANCELLED,
                actor=self.admin,
                reason='Customer requested cancellation.',
                idempotency_key=uuid4(),
                source='admin',
            )
            return order

        step_map = {
            Order.Status.CONFIRMED: [],
            Order.Status.PROCESSING: [Order.Status.PROCESSING],
            Order.Status.SHIPPED: [Order.Status.PROCESSING, Order.Status.SHIPPED],
            Order.Status.OUT_FOR_DELIVERY: [
                Order.Status.PROCESSING,
                Order.Status.SHIPPED,
                Order.Status.OUT_FOR_DELIVERY,
            ],
            Order.Status.DELIVERED: [
                Order.Status.PROCESSING,
                Order.Status.SHIPPED,
                Order.Status.OUT_FOR_DELIVERY,
                Order.Status.DELIVERED,
            ],
        }
        for next_status in step_map[target_status]:
            order = order.transition_to(
                next_status,
                actor=self.admin,
                reason=f'Advance fixture to {next_status}.',
                idempotency_key=uuid4(),
                source='admin',
            )
        return order

    def create_wallet_order(self):
        price = calculate_product_price(self.product.price, self.product.discount_percentage)
        total = price.selling_price + Decimal('50.00')
        credit_wallet(
            customer=self.customer,
            amount=total,
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id=f'admin-payment-wallet-{uuid4()}',
        )
        cart, _ = Cart.objects.get_or_create(customer=self.customer)
        CartItem.objects.filter(cart=cart).delete()
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)
        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.WALLET,
            wallet_amount_inclusive=total,
            idempotency_key=uuid4(),
        )
        return Order.objects.get(checkout_intent=intent)

    def test_list_and_detail_include_cod_and_wallet_without_internal_keys(self):
        cod_pending = self.create_cod_order(target_status=Order.Status.CONFIRMED)
        cod_ready = self.create_cod_order(target_status=Order.Status.OUT_FOR_DELIVERY)
        cod_collected = self.create_cod_order(target_status=Order.Status.DELIVERED)
        cod_collected.record_cod_collection(actor=self.admin, idempotency_key=uuid4())
        cod_cancelled = self.create_cod_order(target_status=Order.Status.CANCELLED)
        wallet_order = self.create_wallet_order()

        response = self.admin_client.get(self.list_url, {'page_size': 50})
        self.assertEqual(response.status_code, 200)
        by_id = {row['id']: row for row in response.data['payments']}

        self.assertIn(cod_pending.pk, by_id)
        self.assertFalse(by_id[cod_pending.pk]['requires_reconciliation'])
        self.assertFalse(by_id[cod_pending.pk]['can_mark_cod_collected'])
        self.assertIsNone(by_id[cod_pending.pk]['pending_refund_id'])
        self.assertNotIn('cod_collection_idempotency_key', by_id[cod_pending.pk])

        self.assertTrue(by_id[cod_ready.pk]['can_mark_cod_collected'])

        collected_row = by_id[cod_collected.pk]
        self.assertEqual(collected_row['payment_status'], Order.PaymentStatus.PAID)
        self.assertIsNotNone(collected_row['cod_collected_at'])
        self.assertTrue(collected_row['cod_collected_by_name'])
        self.assertFalse(collected_row['can_mark_cod_collected'])
        self.assertNotIn('cod_collection_idempotency_key', collected_row)

        self.assertEqual(by_id[cod_cancelled.pk]['status'], Order.Status.CANCELLED)
        self.assertEqual(by_id[wallet_order.pk]['payment_method'], Order.PaymentMethod.WALLET)
        self.assertEqual(by_id[wallet_order.pk]['payment_status'], Order.PaymentStatus.PAID)

        detail = self.admin_client.get(
            reverse('admin-payment-detail', kwargs={'order_id': cod_collected.pk}),
        )
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn('cod_collection_idempotency_key', detail.data['payment'])
        self.assertIsNotNone(detail.data['payment']['cod_collected_at'])

    def test_list_filters_by_payment_method_and_rejects_invalid_method(self):
        online = self.create_online_order()
        cod = self.create_cod_order()
        wallet = self.create_wallet_order()

        cod_resp = self.admin_client.get(self.list_url, {'payment_method': 'cod'})
        self.assertEqual(cod_resp.status_code, 200)
        self.assertEqual([row['id'] for row in cod_resp.data['payments']], [cod.pk])

        rzp_resp = self.admin_client.get(self.list_url, {'payment_method': 'razorpay'})
        self.assertEqual(rzp_resp.status_code, 200)
        self.assertEqual([row['id'] for row in rzp_resp.data['payments']], [online.pk])

        wal_resp = self.admin_client.get(self.list_url, {'payment_method': 'wallet'})
        self.assertEqual(wal_resp.status_code, 200)
        self.assertEqual([row['id'] for row in wal_resp.data['payments']], [wallet.pk])

        invalid = self.admin_client.get(self.list_url, {'payment_method': 'crypto'})
        self.assertEqual(invalid.status_code, 400)

    def test_list_search_matches_id_order_number_customer_and_provider_refs(self):
        unique_address = Address.objects.create(
            user=self.customer,
            full_name='Priya Nair Searchable',
            phone_number='9876543211',
            address_line_1='2 Search Lane',
            city='Kochi',
            state='Kerala',
            postal_code='682002',
            country='India',
        )
        cod = self.create_cod_order(address=unique_address)
        online = self.create_online_order()
        attempt = online.payment_attempts.get()
        attempt.provider_order_id = 'order_test_search_999'
        attempt.save(update_fields=['provider_order_id'])
        PaymentEvent.objects.create(
            order=online,
            attempt=attempt,
            provider_event_id='evt_search_cap',
            provider_capture_id='pay_test_search_888',
            amount=Decimal('150.00'),
            captured_at=online.created_at,
            processing_status=PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
        )

        by_name = self.admin_client.get(self.list_url, {'search': 'Priya Nair'})
        self.assertEqual(by_name.status_code, 200)
        self.assertEqual([row['id'] for row in by_name.data['payments']], [cod.pk])

        by_id = self.admin_client.get(self.list_url, {'search': str(cod.pk)})
        self.assertEqual(by_id.status_code, 200)
        self.assertIn(cod.pk, [row['id'] for row in by_id.data['payments']])

        by_provider_order = self.admin_client.get(self.list_url, {'search': 'order_test_search_999'})
        self.assertEqual(by_provider_order.status_code, 200)
        self.assertEqual([row['id'] for row in by_provider_order.data['payments']], [online.pk])

        by_capture = self.admin_client.get(self.list_url, {'search': 'pay_test_search_888'})
        self.assertEqual(by_capture.status_code, 200)
        self.assertEqual([row['id'] for row in by_capture.data['payments']], [online.pk])

    def test_cod_collect_records_once_is_idempotent_and_enforces_rules(self):
        cod_early = self.create_cod_order(target_status=Order.Status.CONFIRMED)
        cod_ready = self.create_cod_order(target_status=Order.Status.OUT_FOR_DELIVERY)
        cod_cancelled = self.create_cod_order(target_status=Order.Status.CANCELLED)
        online = self.create_online_order()
        wallet = self.create_wallet_order()

        ready_url = reverse('admin-payment-cod-collect', kwargs={'order_id': cod_ready.pk})
        key = str(uuid4())

        # Auth and payload validation
        self.assertEqual(APIClient().post(ready_url, {'idempotency_key': key}).status_code, 401)
        self.assertEqual(self.customer_client.post(ready_url, {'idempotency_key': key}).status_code, 403)
        self.assertEqual(
            self.admin_client.post(ready_url, {'idempotency_key': key, 'extra': True}).status_code,
            400,
        )
        self.assertEqual(
            self.admin_client.post(
                reverse('admin-payment-cod-collect', kwargs={'order_id': 999999}),
                {'idempotency_key': key},
            ).status_code,
            404,
        )

        # Business rule rejections
        self.assertEqual(
            self.admin_client.post(
                reverse('admin-payment-cod-collect', kwargs={'order_id': cod_early.pk}),
                {'idempotency_key': str(uuid4())},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.admin_client.post(
                reverse('admin-payment-cod-collect', kwargs={'order_id': cod_cancelled.pk}),
                {'idempotency_key': str(uuid4())},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.admin_client.post(
                reverse('admin-payment-cod-collect', kwargs={'order_id': online.pk}),
                {'idempotency_key': str(uuid4())},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.admin_client.post(
                reverse('admin-payment-cod-collect', kwargs={'order_id': wallet.pk}),
                {'idempotency_key': str(uuid4())},
            ).status_code,
            409,
        )

        # Success and idempotent replay
        first = self.admin_client.post(ready_url, {'idempotency_key': key})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data['payment']['payment_status'], Order.PaymentStatus.PAID)
        self.assertIsNotNone(first.data['payment']['cod_collected_at'])
        self.assertNotIn('cod_collection_idempotency_key', first.data['payment'])

        replay = self.admin_client.post(ready_url, {'idempotency_key': key})
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.data['payment']['payment_status'], Order.PaymentStatus.PAID)

        duplicate_new_key = self.admin_client.post(ready_url, {'idempotency_key': str(uuid4())})
        self.assertEqual(duplicate_new_key.status_code, 409)

        # Blocked admin denied
        self.admin.is_blocked = True
        self.admin.save(update_fields=['is_blocked'])
        self.assertEqual(self.admin_client.post(ready_url, {'idempotency_key': key}).status_code, 403)



