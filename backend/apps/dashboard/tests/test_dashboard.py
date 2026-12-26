from decimal import Decimal
from datetime import timedelta
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.coupons.models import Coupon
from apps.offers.models import Offer
from apps.orders.models import Order, OrderItem, OrderStatusHistory
from apps.returns_refunds.models import CustomerRefundRequest
from apps.checkout.services import create_order_from_cart
from apps.payments.models import PaymentEvent, Refund
from apps.payments.services import (
    record_verified_online_payment,
    record_verified_refund_completion,
)
from apps.category.models import Category
from apps.products.models import CommerceConfiguration, Product
from apps.wallet.models import WalletTransaction
from apps.wallet.services import credit_wallet


class AdminDashboardAPITests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='dashboard-admin', email='dashboard-admin@example.test',
            password='SecurePass123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='dashboard-customer', email='dashboard-customer@example.test',
            password='SecurePass123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.url = reverse('admin-dashboard')
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.category = Category.objects.create(name='Dashboard category')
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Dashboard Customer',
            phone_number='9876543210',
            address_line_1='1 Dashboard Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )

    def test_dashboard_admin_authorization_and_empty_summary(self):
        response = self.admin_client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['summary']['confirmed_revenue'], '0.00')
        self.assertEqual(response.data['summary']['confirmed_orders'], 0)
        self.assertEqual(response.data['recent_orders'], [])
        self.assertEqual(len(response.data['payment_methods']), 3)
        self.assertEqual(self.customer_client.get(self.url).status_code, 403)
        self.assertEqual(APIClient().get(self.url).status_code, 401)

    def test_dashboard_rejects_invalid_date_range(self):
        response = self.admin_client.get(self.url, {
            'start_date': '2026-12-31',
            'end_date': '2026-12-01',
        })
        self.assertEqual(response.status_code, 400)

    def make_confirmed_order(self, *, payment_method, payable, wallet_amount=Decimal('0.00'),
                             name='Dashboard Product'):
        now = timezone.now()
        item_subtotal = payable - Decimal('50.00') + wallet_amount
        if payment_method == Order.PaymentMethod.COD:
            product = Product.objects.create(
                name=name,
                price=item_subtotal,
                category=self.category,
                stock_quantity=10,
                maximum_quantity_per_customer=5,
                is_published=True,
            )
            cart, _ = Cart.objects.get_or_create(customer=self.customer)
            CartItem.objects.create(cart=cart, product=product, quantity=1)
            checkout_key = uuid4()
            order = create_order_from_cart(
                customer=self.customer,
                delivery_address=self.address,
                payment_method=Order.PaymentMethod.COD,
                shipping_amount_inclusive=Decimal('50.00'),
                wallet_amount_inclusive=wallet_amount,
                idempotency_key=checkout_key,
                cart_snapshot=(
                    [{'product_id': product.pk, 'quantity': 1}]
                    if wallet_amount > Decimal('0.00') else None
                ),
            )
            cod_key = uuid4()
            for status in (
                Order.Status.PROCESSING,
                Order.Status.SHIPPED,
                Order.Status.OUT_FOR_DELIVERY,
            ):
                order = order.transition_to(
                    status,
                    actor=self.admin,
                    idempotency_key=uuid4(),
                )
            return order.record_cod_collection(
                actor=self.admin,
                idempotency_key=cod_key,
            )

        if payment_method == Order.PaymentMethod.RAZORPAY:
            status = Order.Status.PENDING_PAYMENT
            payment_status = Order.PaymentStatus.PENDING
            verification_reference = None
            verified_at = None
            cod_collected_at = None
            cod_collected_by = None
            cod_key = None
        else:
            status = Order.Status.CONFIRMED
            payment_status = Order.PaymentStatus.PAID
            verification_reference = None
            verified_at = None
            cod_collected_at = None
            cod_collected_by = None
            cod_key = None

        order = Order.objects.create(
            customer=self.customer,
            delivery_address=self.address,
            customer_name_snapshot='Dashboard Customer',
            customer_mobile_snapshot='9876543210',
            delivery_address_line_1_snapshot='1 Dashboard Road',
            delivery_address_line_2_snapshot='',
            delivery_city_snapshot='Kochi',
            delivery_state_snapshot='Kerala',
            delivery_postal_code_snapshot='682001',
            delivery_country_snapshot='India',
            status=status,
            payment_method=payment_method,
            payment_status=payment_status,
            currency='INR',
            items_subtotal_inclusive=item_subtotal,
            shipping_amount_inclusive=Decimal('50.00'),
            coupon_discount_inclusive=Decimal('0.00'),
            coupon_code_snapshot='',
            wallet_amount_inclusive=wallet_amount,
            payable_total_inclusive=payable,
            confirmed_at=now if status == Order.Status.CONFIRMED else None,
            payment_verification_reference=verification_reference,
            payment_verified_at=verified_at,
            cod_collected_at=cod_collected_at,
            cod_collected_by=cod_collected_by,
            cod_collection_idempotency_key=cod_key,
        )
        product = Product.objects.create(
            name=name,
            price=item_subtotal,
            category=self.category,
            stock_quantity=10,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        OrderItem.objects.create(
            order=order,
            product=product,
            product_name_snapshot=name,
            original_unit_price_inclusive=item_subtotal,
            discount_percentage_snapshot=Decimal('0.00'),
            unit_price_inclusive=item_subtotal,
            quantity=1,
            line_total_inclusive=item_subtotal,
        )
        if payment_method == Order.PaymentMethod.RAZORPAY:
            record_verified_online_payment(
                order_id=order.pk,
                provider_reference=f'verification-{uuid4()}',
                verified_at=now,
                idempotency_key=uuid4(),
            )
            order.refresh_from_db()
        return order

    def test_dashboard_aggregates_confirmed_revenue_payment_mix_and_promotions(self):
        razorpay_order = self.make_confirmed_order(
            payment_method=Order.PaymentMethod.RAZORPAY,
            payable=Decimal('150.00'),
            name='Razorpay Dashboard Product',
        )
        wallet_funding_key = uuid4()
        credit_wallet(
            customer=self.customer,
            amount=Decimal('20.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=wallet_funding_key,
            reference_type='dashboard_test_funding',
            reference_id=str(wallet_funding_key),
        )
        cod_order = self.make_confirmed_order(
            payment_method=Order.PaymentMethod.COD,
            payable=Decimal('100.00'),
            wallet_amount=Decimal('20.00'),
            name='COD Dashboard Product',
        )

        event = PaymentEvent.objects.get(order=razorpay_order)
        refund = Refund.objects.create(
            order=razorpay_order,
            payment_event=event,
            provider='razorpay',
            amount=Decimal('30.00'),
            currency='INR',
            reason_code=Refund.ReasonCode.ORDER_CANCELLED,
            reason='Dashboard test refund',
        )
        record_verified_refund_completion(
            refund_id=refund.pk,
            order_id=razorpay_order.pk,
            payment_event_id=event.pk,
            provider_refund_id=f'refund-{uuid4()}',
            completed_at=timezone.now(),
        )

        Coupon.objects.create(
            code='DASH-COUPON',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
            is_active=True,
        )
        now = timezone.now()
        Offer.objects.create(
            name='Dashboard Offer',
            description='Dashboard test offer',
            discount_type=Offer.DiscountType.PERCENTAGE,
            discount_value=Decimal('10.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )

        response = self.admin_client.get(self.url)
        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual(data['summary']['confirmed_revenue'], '220.00')
        self.assertEqual(data['summary']['confirmed_orders'], 2)
        methods = {item['method']: item for item in data['payment_methods']}
        self.assertEqual(methods['razorpay']['revenue'], '120.00')
        self.assertEqual(methods['cod']['revenue'], '80.00')
        self.assertEqual(methods['wallet']['revenue'], '20.00')
        self.assertEqual(methods['razorpay']['percentage'], '54.55')
        self.assertEqual(methods['cod']['percentage'], '36.36')
        self.assertEqual(methods['wallet']['percentage'], '9.09')
        self.assertEqual(len(data['recent_orders']), 2)
        recent_by_number = {item['order_number']: item for item in data['recent_orders']}
        self.assertIn(str(cod_order.order_number), recent_by_number)
        self.assertIn(str(razorpay_order.order_number), recent_by_number)
        cod_recent = recent_by_number[str(cod_order.order_number)]
        razorpay_recent = recent_by_number[str(razorpay_order.order_number)]
        self.assertEqual(cod_recent['payment_method'], Order.PaymentMethod.COD)
        self.assertEqual(cod_recent['total'], '100.00')
        self.assertEqual(cod_recent['status'], Order.Status.OUT_FOR_DELIVERY)
        self.assertEqual(razorpay_recent['payment_method'], Order.PaymentMethod.RAZORPAY)
        self.assertEqual(razorpay_recent['total'], '150.00')
        self.assertEqual(razorpay_recent['status'], Order.Status.CONFIRMED)
        self.assertEqual(
            [item['order_number'] for item in data['recent_orders']],
            [str(cod_order.order_number), str(razorpay_order.order_number)],
        )
        self.assertEqual(data['summary']['active_coupons'], 1)
        self.assertEqual(data['summary']['active_offers'], 1)

    def test_dashboard_inventory_alert_and_refund_summary(self):
        low_stock = Product.objects.create(
            name='Low Stock Dashboard Product',
            price=Decimal('100.00'),
            category=self.category,
            stock_quantity=3,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        out_of_stock = Product.objects.create(
            name='Out Dashboard Product',
            price=Decimal('100.00'),
            category=self.category,
            stock_quantity=0,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        order = self.make_confirmed_order(
            payment_method=Order.PaymentMethod.RAZORPAY,
            payable=Decimal('150.00'),
            name='Refund Dashboard Product',
        )
        order.transition_to(
            Order.Status.CANCELLED,
            actor=self.admin,
            reason='Dashboard refund request',
            idempotency_key=uuid4(),
            source=OrderStatusHistory.ActorType.ADMIN,
        )

        response = self.admin_client.get(self.url)
        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual(data['summary']['low_stock_products'], 1)
        self.assertEqual(data['summary']['out_of_stock_products'], 1)
        self.assertEqual(data['summary']['open_refund_requests'], 1)
        low_ids = {item['id'] for item in data['inventory_alerts']['low_stock']}
        out_ids = {item['id'] for item in data['inventory_alerts']['out_of_stock']}
        self.assertIn(low_stock.pk, low_ids)
        self.assertIn(out_of_stock.pk, out_ids)
        self.assertEqual(len(data['refund_requests']), 1)
        refund_request = data['refund_requests'][0]
        self.assertEqual(refund_request['order_id'], order.pk)
        self.assertEqual(refund_request['customer'], 'Dashboard Customer')
        self.assertEqual(refund_request['amount'], '150.00')
        self.assertEqual(refund_request['status'], CustomerRefundRequest.Status.PENDING_REVIEW)
        self.assertEqual(refund_request['wallet_status'], 'not_credited_by_request_decision')
