from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.category.models import Category
from apps.checkout.services import (
    create_checkout_intent_from_cart,
    create_order_from_cart,
    fulfill_checkout_intent,
)
from apps.coupons.models import Coupon
from apps.inventory.models import InventoryMovement
from apps.inventory.services import restore_return_item_inventory_locked
from apps.orders.models import CommerceConfiguration, Order, OrderStatusHistory
from apps.payments.models import Refund
from apps.payments.services import (
    record_verified_checkout_intent_capture,
    record_verified_online_payment,
)
from apps.payments.tests.helpers import create_legacy_pending_order
from apps.products.models import Product
from apps.returns_refunds.models import ReturnRequest, ReturnRequestItem
from apps.returns_refunds.return_services import (
    ReturnRequestConflictError,
    _allocate_coupon_shares,
    approve_return_request,
    create_return_request,
    get_order_return_eligibility,
    get_return_deadline,
    reject_return_request,
)
from apps.wallet.models import Wallet, WalletTransaction
from apps.wallet.services import WalletOperationError, credit_wallet

IST = ZoneInfo('Asia/Kolkata')


class ReturnWorkflowFixtureMixin:
    def setUp(self):
        super().setUp()
        self.customer = self.make_user('ret-customer', 'customer')
        self.other_customer = self.make_user('ret-other', 'customer')
        self.admin = self.make_user('ret-admin', 'admin')
        self.address = self.make_address(self.customer, 'Return Customer')
        self.category = Category.objects.create(name=f'Return Cat {uuid4().hex[:6]}')
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        self.product_a = Product.objects.create(
            name='Return Sofa',
            price=Decimal('3000.00'),
            category=self.category,
            stock_quantity=50,
            maximum_quantity_per_customer=10,
            is_published=True,
        )
        self.product_b = Product.objects.create(
            name='Return Lamp',
            price=Decimal('1000.00'),
            category=self.category,
            stock_quantity=50,
            maximum_quantity_per_customer=10,
            is_published=True,
        )
        self.cart = Cart.objects.create(customer=self.customer)
        self.client = APIClient()

    @staticmethod
    def make_user(username, role):
        return User.objects.create_user(
            username=f'{username}-{uuid4().hex[:6]}',
            email=f'{username}-{uuid4().hex[:6]}@example.test',
            password='SafePassword123!',
            role=role,
        )

    @staticmethod
    def make_address(user, name):
        return Address.objects.create(
            user=user,
            full_name=name,
            phone_number='9876543210',
            address_line_1='12 Return Street',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )

    def make_cod_order(self, items=None, *, collect=True, wallet_amount=Decimal('0.00'),
                       coupon_code=None, shipping=Decimal('100.00')):
        items = items or [(self.product_a, 2)]
        self.cart.items.all().delete()
        for product, qty in items:
            CartItem.objects.create(cart=self.cart, product=product, quantity=qty)
        if wallet_amount > Decimal('0.00'):
            credit_wallet(
                customer=self.customer,
                amount=wallet_amount,
                reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
                idempotency_key=uuid4(),
                reference_type='test_seed',
                reference_id=str(uuid4()),
            )
        order = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.COD,
            shipping_amount_inclusive=shipping,
            wallet_amount_inclusive=wallet_amount,
            coupon_code=coupon_code,
            idempotency_key=uuid4() if wallet_amount > Decimal('0.00') else None,
        )
        self.deliver_order(order, collect_cod=collect)
        order.refresh_from_db()
        return order

    def make_razorpay_order(self, items=None, *, wallet_amount=Decimal('0.00'),
                            coupon_code=None, shipping=Decimal('100.00')):
        items = items or [(self.product_a, 2)]
        self.cart.items.all().delete()
        for product, qty in items:
            CartItem.objects.create(cart=self.cart, product=product, quantity=qty)
        if wallet_amount > Decimal('0.00'):
            credit_wallet(
                customer=self.customer,
                amount=wallet_amount,
                reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
                idempotency_key=uuid4(),
                reference_type='test_seed',
                reference_id=str(uuid4()),
            )
        intent = create_checkout_intent_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            wallet_amount_inclusive=wallet_amount,
            coupon_code=coupon_code,
            shipping_amount_inclusive=shipping,
            idempotency_key=uuid4(),
        )
        attempt = intent.payment_attempts.get()
        attempt.provider_order_id = f'ret_rzp_{uuid4().hex[:16]}'
        attempt.save(update_fields=['provider_order_id', 'updated_at'])
        order = record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference=f'ret_pay_{uuid4().hex[:16]}',
            provider_event_id=f'ret_evt_{uuid4().hex[:16]}',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
        )
        self.deliver_order(order, collect_cod=False)
        order.refresh_from_db()
        return order

    def make_wallet_order(self, items=None, *, coupon_code=None, shipping=Decimal('100.00')):
        items = items or [(self.product_b, 2)]
        total = sum((p.price * q for p, q in items), Decimal('0.00')) + shipping
        self.cart.items.all().delete()
        for product, qty in items:
            CartItem.objects.create(cart=self.cart, product=product, quantity=qty)
        credit_wallet(
            customer=self.customer,
            amount=total,
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_seed',
            reference_id=str(uuid4()),
        )
        intent = create_checkout_intent_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.WALLET,
            wallet_amount_inclusive=total if not coupon_code else total - Decimal('300.00'),
            coupon_code=coupon_code,
            shipping_amount_inclusive=shipping,
            idempotency_key=uuid4(),
        )
        fulfill_checkout_intent(intent_id=intent.pk)
        order = Order.objects.get(checkout_intent=intent)
        self.deliver_order(order, collect_cod=False)
        order.refresh_from_db()
        return order

    def deliver_order(self, order, *, collect_cod=False, delivered_at=None):
        order.transition_to(Order.Status.PROCESSING, actor=self.admin, idempotency_key=uuid4())
        order.transition_to(Order.Status.SHIPPED, actor=self.admin, idempotency_key=uuid4())
        order.transition_to(Order.Status.OUT_FOR_DELIVERY, actor=self.admin, idempotency_key=uuid4())
        order.transition_to(Order.Status.DELIVERED, actor=self.admin, idempotency_key=uuid4())
        if collect_cod and order.payment_method == Order.PaymentMethod.COD:
            order.record_cod_collection(actor=self.admin, idempotency_key=uuid4())
        if delivered_at is not None:
            Order._base_manager.filter(pk=order.pk).update(delivered_at=delivered_at)
        order.refresh_from_db()

    def make_return_url(self, order_id):
        return reverse('customer-order-returns', kwargs={'order_id': order_id})


class ReturnEligibilityAndCreationTests(ReturnWorkflowFixtureMixin, TestCase):
    def test_only_delivered_orders_with_delivered_at_are_eligible(self):
        self.cart.items.all().delete()
        CartItem.objects.create(cart=self.cart, product=self.product_a, quantity=1)
        confirmed = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.COD,
        )
        self.assertFalse(get_order_return_eligibility(confirmed)['eligible'])

        confirmed = confirmed.transition_to(Order.Status.PROCESSING, actor=self.admin, idempotency_key=uuid4())
        self.assertFalse(get_order_return_eligibility(confirmed)['eligible'])
        confirmed = confirmed.transition_to(Order.Status.SHIPPED, actor=self.admin, idempotency_key=uuid4())
        self.assertFalse(get_order_return_eligibility(confirmed)['eligible'])
        confirmed = confirmed.transition_to(Order.Status.OUT_FOR_DELIVERY, actor=self.admin, idempotency_key=uuid4())
        confirmed = confirmed.record_cod_collection(actor=self.admin, idempotency_key=uuid4())
        self.assertFalse(get_order_return_eligibility(confirmed)['eligible'])

        confirmed = confirmed.transition_to(Order.Status.DELIVERED, actor=self.admin, idempotency_key=uuid4())
        self.assertTrue(get_order_return_eligibility(confirmed)['eligible'])

        Order._base_manager.filter(pk=confirmed.pk).update(delivered_at=None)
        confirmed.refresh_from_db()
        result = get_order_return_eligibility(confirmed)
        self.assertFalse(result['eligible'])
        self.assertIsNone(result['deadline_at'])

    def test_ist_day0_day7_final_microsecond_and_day8_boundaries(self):
        delivered_at = datetime(2026, 5, 1, 14, 30, 0, tzinfo=IST)
        order = self.make_cod_order(collect=True)
        Order._base_manager.filter(pk=order.pk).update(delivered_at=delivered_at)
        order.refresh_from_db()

        deadline = get_return_deadline(delivered_at)
        self.assertEqual(deadline, datetime(2026, 5, 8, 23, 59, 59, 999999, tzinfo=IST))
        self.assertTrue(get_order_return_eligibility(order, now=delivered_at)['eligible'])
        self.assertTrue(get_order_return_eligibility(order, now=deadline)['eligible'])
        day8_start = deadline + timedelta(microseconds=1)
        self.assertFalse(get_order_return_eligibility(order, now=day8_start)['eligible'])

    def test_payment_method_eligibility_rules(self):
        unpaid_cod = self.make_cod_order(collect=False)
        self.assertFalse(get_order_return_eligibility(unpaid_cod)['eligible'])

        paid_cod = self.make_cod_order(items=[(self.product_b, 1)], collect=True)
        self.assertTrue(get_order_return_eligibility(paid_cod)['eligible'])

        paid_rzp = self.make_razorpay_order(items=[(self.product_b, 1)])
        self.assertTrue(get_order_return_eligibility(paid_rzp)['eligible'])

        paid_wallet = self.make_wallet_order(items=[(self.product_b, 1)])
        self.assertTrue(get_order_return_eligibility(paid_wallet)['eligible'])

    def test_multi_item_partial_qty_all_reasons_and_other_explanation(self):
        order = self.make_cod_order(items=[(self.product_a, 2), (self.product_b, 3)])
        oi_a = order.items.get(product=self.product_a)
        oi_b = order.items.get(product=self.product_b)

        # Missing Other explanation rejected via API (400)
        self.client.force_authenticate(self.customer)
        bad = self.client.post(
            self.make_return_url(order.pk),
            {
                'idempotency_key': str(uuid4()),
                'items': [{'order_item_id': oi_a.pk, 'quantity': 1, 'reason': 'Other', 'explanation': '   '}],
            },
            format='json',
        )
        self.assertEqual(bad.status_code, 400)

        # Duplicate item ID rejected
        dup = self.client.post(
            self.make_return_url(order.pk),
            {
                'idempotency_key': str(uuid4()),
                'items': [
                    {'order_item_id': oi_a.pk, 'quantity': 1, 'reason': 'Damaged or defective'},
                    {'order_item_id': oi_a.pk, 'quantity': 1, 'reason': 'Missing parts'},
                ],
            },
            format='json',
        )
        self.assertEqual(dup.status_code, 400)

        # Exceeding quantity rejected
        over = self.client.post(
            self.make_return_url(order.pk),
            {
                'idempotency_key': str(uuid4()),
                'items': [{'order_item_id': oi_a.pk, 'quantity': 3, 'reason': 'Wrong item received'}],
            },
            format='json',
        )
        self.assertEqual(over.status_code, 400)

        # Valid multi-item partial submission
        key = str(uuid4())
        payload = {
            'idempotency_key': key,
            'items': [
                {'order_item_id': oi_a.pk, 'quantity': 1, 'reason': 'Item not as described'},
                {'order_item_id': oi_b.pk, 'quantity': 2, 'reason': 'Other', 'explanation': 'Scratched base'},
            ],
        }
        created = self.client.post(self.make_return_url(order.pk), payload, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(len(created.data['return_request']['items']), 2)

        # Identical replay returns 200 with same ID
        replay = self.client.post(self.make_return_url(order.pk), payload, format='json')
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay.data['return_request']['id'], created.data['return_request']['id'])

        # Same key with different payload returns 409
        conflict_payload = {
            'idempotency_key': key,
            'items': [{'order_item_id': oi_a.pk, 'quantity': 2, 'reason': 'No longer needed'}],
        }
        conflict = self.client.post(self.make_return_url(order.pk), conflict_payload, format='json')
        self.assertEqual(conflict.status_code, 409, conflict.data)

        # Different key on same order returns 409 (one request per order)
        second = self.client.post(
            self.make_return_url(order.pk),
            {
                'idempotency_key': str(uuid4()),
                'items': [{'order_item_id': oi_a.pk, 'quantity': 1, 'reason': 'No longer needed'}],
            },
            format='json',
        )
        self.assertEqual(second.status_code, 409, second.data)

        # Confirm zero wallet/inventory side effects on submission
        self.assertFalse(Wallet.objects.filter(customer=self.customer).exists())
        self.assertFalse(InventoryMovement.objects.filter(
            order_item__order=order, movement_type=InventoryMovement.Type.SALE_RESTORE,
        ).exists())

    def test_ownership_and_role_permissions(self):
        order = self.make_cod_order(items=[(self.product_b, 1)])
        oi = order.items.get()
        url = self.make_return_url(order.pk)

        # Unauthenticated
        self.assertEqual(self.client.get(url).status_code, 401)
        # Other customer gets 404
        self.client.force_authenticate(self.other_customer)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(
            self.client.post(url, {'idempotency_key': str(uuid4()), 'items': [{'order_item_id': oi.pk, 'quantity': 1, 'reason': 'No longer needed'}]}, format='json').status_code,
            404,
        )
        # Admin cannot use customer endpoint
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(url).status_code, 403)
        # Customer cannot access admin endpoints
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.get(reverse('admin-return-request-list')).status_code, 403)

    def test_all_six_reasons_are_accepted(self):
        for reason in (
            'Damaged or defective',
            'Wrong item received',
            'Missing parts',
            'Item not as described',
            'No longer needed',
            'Other',
        ):
            order = self.make_cod_order(items=[(self.product_b, 1)])
            oi = order.items.get()
            req = create_return_request(
                order_id=order.pk,
                customer=self.customer,
                items=[{
                    'order_item_id': oi.pk,
                    'quantity': 1,
                    'reason': reason,
                    'explanation': 'Details for other' if reason == 'Other' else '',
                }],
                idempotency_key=uuid4(),
            )
            self.assertEqual(req.items.get().reason, reason)

    def test_eligibility_rechecked_under_lock_on_approval(self):
        order = self.make_cod_order(items=[(self.product_b, 1)], collect=True)
        oi = order.items.get()
        req = create_return_request(
            order_id=order.pk,
            customer=self.customer,
            items=[{'order_item_id': oi.pk, 'quantity': 1, 'reason': 'No longer needed'}],
            idempotency_key=uuid4(),
        )
        r_item = req.items.get()
        Order._base_manager.filter(pk=order.pk).update(payment_status=Order.PaymentStatus.REFUNDED)
        with self.assertRaises(ValidationError):
            approve_return_request(
                return_id=req.pk,
                actor=self.admin,
                item_decisions=[{
                    'item_id': r_item.pk,
                    'accepted_quantity': 1,
                    'rejected_quantity': 0,
                    'saleable_quantity': 1,
                    'is_saleable': True,
                }],
            )


class ReturnAdminRefundWalletAndInventoryTests(ReturnWorkflowFixtureMixin, TestCase):
    def _create_request(self, order, item_specs):
        return create_return_request(
            order_id=order.pk,
            customer=self.customer,
            items=item_specs,
            idempotency_key=uuid4(),
        )

    def test_approve_partial_and_full_refunds_for_razorpay_cod_and_wallet(self):
        # 1. Razorpay full return with company fault -> REFUNDED (includes shipping)
        rz_order = self.make_razorpay_order(items=[(self.product_b, 2)], shipping=Decimal('100.00'))
        rz_item = rz_order.items.get()
        rz_req = self._create_request(rz_order, [{'order_item_id': rz_item.pk, 'quantity': 2, 'reason': 'Damaged or defective'}])
        rz_ri = rz_req.items.get()
        with patch('apps.payments.services.record_verified_refund_completion') as mock_rz_refund:
            approved = approve_return_request(
                return_id=rz_req.pk,
                actor=self.admin,
                item_decisions=[{'item_id': rz_ri.pk, 'accepted_quantity': 2, 'rejected_quantity': 0, 'saleable_quantity': 0, 'is_saleable': False}],
                inspection_notes='Broken frame',
            )
            mock_rz_refund.assert_not_called()
        rz_order.refresh_from_db()
        self.assertEqual(approved.product_refund_amount, Decimal('2000.00'))
        self.assertEqual(approved.shipping_refund_amount, Decimal('100.00'))
        self.assertEqual(approved.refund_amount, Decimal('2100.00'))
        self.assertTrue(approved.wallet_credited)
        self.assertEqual(rz_order.payment_status, Order.PaymentStatus.REFUNDED)
        self.assertEqual(rz_order.status, Order.Status.DELIVERED)
        self.assertEqual(Refund.objects.count(), 0)

        # 2. COD preference return (no shipping refund) -> PARTIALLY_REFUNDED
        cod_order = self.make_cod_order(items=[(self.product_b, 2)], shipping=Decimal('100.00'), collect=True)
        cod_item = cod_order.items.get()
        cod_req = self._create_request(cod_order, [{'order_item_id': cod_item.pk, 'quantity': 2, 'reason': 'No longer needed'}])
        cod_ri = cod_req.items.get()
        cod_approved = approve_return_request(
            return_id=cod_req.pk,
            actor=self.admin,
            item_decisions=[{'item_id': cod_ri.pk, 'accepted_quantity': 2, 'rejected_quantity': 0, 'saleable_quantity': 2, 'is_saleable': True}],
            inspection_notes='Resaleable',
        )
        cod_order.refresh_from_db()
        self.assertEqual(cod_approved.product_refund_amount, Decimal('2000.00'))
        self.assertEqual(cod_approved.shipping_refund_amount, Decimal('0.00'))
        self.assertEqual(cod_order.payment_status, Order.PaymentStatus.PARTIALLY_REFUNDED)
        self.assertEqual(cod_order.status, Order.Status.DELIVERED)

        # 3. Wallet-only full return with company fault -> REFUNDED (exercises orders.0007 constraint)
        wal_order = self.make_wallet_order(items=[(self.product_b, 1)], shipping=Decimal('100.00'))
        wal_item = wal_order.items.get()
        wal_req = self._create_request(wal_order, [{'order_item_id': wal_item.pk, 'quantity': 1, 'reason': 'Missing parts'}])
        wal_ri = wal_req.items.get()
        wal_approved = approve_return_request(
            return_id=wal_req.pk,
            actor=self.admin,
            item_decisions=[{'item_id': wal_ri.pk, 'accepted_quantity': 1, 'rejected_quantity': 0, 'saleable_quantity': 0, 'is_saleable': False}],
        )
        wal_order.refresh_from_db()
        self.assertEqual(wal_approved.shipping_refund_amount, Decimal('100.00'))
        self.assertEqual(wal_approved.refund_amount, Decimal('1100.00'))
        self.assertEqual(wal_order.payment_status, Order.PaymentStatus.REFUNDED)
        self.assertEqual(wal_order.status, Order.Status.DELIVERED)

    def test_other_company_fault_classification_and_coupon_refund(self):
        Coupon.objects.create(
            code='SAVE300RET',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
        )
        order = self.make_cod_order(
            items=[(self.product_a, 2)],  # subtotal = 6000 > 5000 -> coupon 300 -> net 5700 + 100 shipping
            coupon_code='SAVE300RET',
            shipping=Decimal('100.00'),
        )
        oi = order.items.get()
        req = self._create_request(order, [{
            'order_item_id': oi.pk,
            'quantity': 1,
            'reason': 'Other',
            'explanation': 'Courier dropped box and cracked corner',
        }])
        ri = req.items.get()

        # Admin explicitly marks Other as company_fault=True -> refunds original shipping
        approved = approve_return_request(
            return_id=req.pk,
            actor=self.admin,
            item_decisions=[{
                'item_id': ri.pk,
                'accepted_quantity': 1,
                'rejected_quantity': 0,
                'saleable_quantity': 0,
                'is_saleable': False,
                'company_fault': True,
            }],
            inspection_notes='Verified courier damage',
        )
        # Net line = 6000 - 300 = 5700 -> half = 2850 + shipping 100 = 2950
        self.assertEqual(approved.product_refund_amount, Decimal('2850.00'))
        self.assertEqual(approved.shipping_refund_amount, Decimal('100.00'))
        self.assertEqual(approved.refund_amount, Decimal('2950.00'))
        self.assertTrue(approved.items.get().company_fault)

        # Retry with identical payload succeeds without duplicating credit
        wallet_count = WalletTransaction.objects.filter(reference_type='return_request', reference_id=str(req.pk)).count()
        retry = approve_return_request(
            return_id=req.pk,
            actor=self.admin,
            item_decisions=[{
                'item_id': ri.pk,
                'accepted_quantity': 1,
                'rejected_quantity': 0,
                'saleable_quantity': 0,
                'is_saleable': False,
                'company_fault': True,
            }],
            inspection_notes='Verified courier damage',
        )
        self.assertEqual(retry.pk, approved.pk)
        self.assertEqual(
            WalletTransaction.objects.filter(reference_type='return_request', reference_id=str(req.pk)).count(),
            wallet_count,
        )

        # Retry with flipped company_fault or different inspection_notes fails with conflict
        with self.assertRaises(ReturnRequestConflictError):
            approve_return_request(
                return_id=req.pk,
                actor=self.admin,
                item_decisions=[{
                    'item_id': ri.pk,
                    'accepted_quantity': 1,
                    'rejected_quantity': 0,
                    'saleable_quantity': 0,
                    'is_saleable': False,
                    'company_fault': False,
                }],
                inspection_notes='Verified courier damage',
            )
        with self.assertRaises(ReturnRequestConflictError):
            approve_return_request(
                return_id=req.pk,
                actor=self.admin,
                item_decisions=[{
                    'item_id': ri.pk,
                    'accepted_quantity': 1,
                    'rejected_quantity': 0,
                    'saleable_quantity': 0,
                    'is_saleable': False,
                    'company_fault': True,
                }],
                inspection_notes='Changed note',
            )

    def test_contradictory_saleability_flags_and_rejection_idempotency(self):
        order = self.make_cod_order(items=[(self.product_b, 2)])
        oi = order.items.get()
        req = self._create_request(order, [{'order_item_id': oi.pk, 'quantity': 2, 'reason': 'No longer needed'}])
        ri = req.items.get()

        self.client.force_authenticate(self.admin)
        approve_url = reverse('admin-return-request-approve', kwargs={'return_id': req.pk})
        bad_res = self.client.post(
            approve_url,
            {
                'items': [{
                    'item_id': ri.pk,
                    'accepted_quantity': 2,
                    'rejected_quantity': 0,
                    'saleable_quantity': 0,
                    'is_saleable': True,
                }],
            },
            format='json',
        )
        self.assertEqual(bad_res.status_code, 400)

        with self.assertRaises(ValidationError):
            approve_return_request(
                return_id=req.pk,
                actor=self.admin,
                item_decisions=[{
                    'item_id': ri.pk,
                    'accepted_quantity': 2,
                    'rejected_quantity': 0,
                    'saleable_quantity': 1,
                    'is_saleable': False,
                }],
            )

        # Rejection requires reason; identical retry ok; conflicting retry raises conflict
        reject_url = reverse('admin-return-request-reject', kwargs={'return_id': req.pk})
        self.assertEqual(self.client.post(reject_url, {'rejection_reason': '   '}, format='json').status_code, 400)
        rej = reject_return_request(
            return_id=req.pk,
            actor=self.admin,
            rejection_reason='Used condition',
            inspection_notes='Visible wear',
        )
        self.assertEqual(rej.status, ReturnRequest.Status.REJECTED)
        same_rej = reject_return_request(
            return_id=req.pk,
            actor=self.admin,
            rejection_reason='Used condition',
            inspection_notes='Visible wear',
        )
        self.assertEqual(same_rej.pk, rej.pk)
        with self.assertRaises(ReturnRequestConflictError):
            reject_return_request(
                return_id=req.pk,
                actor=self.admin,
                rejection_reason='Different reason',
                inspection_notes='Visible wear',
            )
        with self.assertRaises(ReturnRequestConflictError):
            reject_return_request(
                return_id=req.pk,
                actor=self.admin,
                rejection_reason='Used condition',
                inspection_notes='Different note',
            )

    def test_coupon_allocation_skips_zero_priced_final_line_item(self):
        items = [
            SimpleNamespace(pk=1, line_total_inclusive=Decimal('100.00')),
            SimpleNamespace(pk=2, line_total_inclusive=Decimal('100.00')),
            SimpleNamespace(pk=3, line_total_inclusive=Decimal('0.00')),
        ]
        shares = _allocate_coupon_shares(items, Decimal('10.01'))
        self.assertEqual(shares[3], Decimal('0.00'))
        self.assertEqual(shares[1] + shares[2], Decimal('10.01'))

    def test_wallet_error_rolls_back_approval_and_stock_and_returns_safe_409(self):
        order = self.make_cod_order(items=[(self.product_b, 2)])
        oi = order.items.get()
        before_stock = Product.objects.get(pk=self.product_b.pk).stock_quantity
        req = self._create_request(order, [{'order_item_id': oi.pk, 'quantity': 2, 'reason': 'No longer needed'}])
        ri = req.items.get()

        self.client.force_authenticate(self.admin)
        with patch('apps.returns_refunds.return_services.credit_wallet', side_effect=WalletOperationError('secret internal error')):
            res = self.client.post(
                reverse('admin-return-request-approve', kwargs={'return_id': req.pk}),
                {
                    'items': [{
                        'item_id': ri.pk,
                        'accepted_quantity': 2,
                        'rejected_quantity': 0,
                        'saleable_quantity': 2,
                        'is_saleable': True,
                    }],
                },
                format='json',
            )
        self.assertEqual(res.status_code, 409)
        self.assertNotIn('secret internal error', str(res.data))

        req.refresh_from_db()
        order.refresh_from_db()
        self.product_b.refresh_from_db()
        self.assertEqual(req.status, ReturnRequest.Status.PENDING_REVIEW)
        self.assertFalse(req.wallet_credited)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.product_b.stock_quantity, before_stock)

    def test_inventory_requires_prior_commit_respects_bounds_and_handles_soft_deleted(self):
        # Legacy order without SALE_COMMIT -> inventory_restored remains False, stock untouched
        legacy = create_legacy_pending_order(
            customer=self.customer,
            address=self.address,
            product=self.product_b,
            quantity=1,
            shipping=Decimal('0.00'),
        )
        now = timezone.now()
        Order._base_manager.filter(pk=legacy.pk).update(
            status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.PAID,
            payment_verification_reference=f'leg_pay_{uuid4().hex[:10]}',
            payment_verified_at=now,
            confirmed_at=now,
            updated_at=now,
        )
        legacy.refresh_from_db()
        confirmed_history = OrderStatusHistory(
            order=legacy,
            previous_status=Order.Status.PENDING_PAYMENT,
            new_status=Order.Status.CONFIRMED,
            actor=None,
            actor_type=OrderStatusHistory.ActorType.PROVIDER,
            reason_code='legacy_verified_payment',
            reason='Legacy verified payment fixture without InventoryMovement ledger row.',
            idempotency_key=uuid4(),
        )
        confirmed_history._order_transition_authorized = True
        confirmed_history.save()
        self.deliver_order(legacy, collect_cod=False)
        leg_item = legacy.items.get()
        self.assertFalse(InventoryMovement.objects.filter(
            order_item=leg_item,
            movement_type__in=(
                InventoryMovement.Type.SALE_COMMIT,
                InventoryMovement.Type.RESERVATION_COMMIT,
            ),
        ).exists())
        stock_before = Product.objects.get(pk=self.product_b.pk).stock_quantity

        req = self._create_request(legacy, [{'order_item_id': leg_item.pk, 'quantity': 1, 'reason': 'No longer needed'}])
        ri = req.items.get()
        approved = approve_return_request(
            return_id=req.pk,
            actor=self.admin,
            item_decisions=[{'item_id': ri.pk, 'accepted_quantity': 1, 'rejected_quantity': 0, 'saleable_quantity': 1, 'is_saleable': True}],
        )
        self.product_b.refresh_from_db()
        self.assertFalse(approved.items.get().inventory_restored)
        self.assertEqual(self.product_b.stock_quantity, stock_before)

        # Quantity bounds on helper
        with self.assertRaises(ValidationError):
            restore_return_item_inventory_locked(
                order_item=leg_item,
                quantity=0,
                actor=self.admin,
                reason='invalid',
                idempotency_key=uuid4(),
                using='default',
            )
        with self.assertRaises(ValidationError):
            restore_return_item_inventory_locked(
                order_item=leg_item,
                quantity=leg_item.quantity + 1,
                actor=self.admin,
                reason='too many',
                idempotency_key=uuid4(),
                using='default',
            )

        # Soft-deleted & unpublished product restores physical stock via _base_manager
        order_sd = self.make_cod_order(items=[(self.product_a, 2), (self.product_b, 1)])
        oi_a = order_sd.items.get(product=self.product_a)
        oi_b = order_sd.items.get(product=self.product_b)
        Product._base_manager.filter(pk=self.product_a.pk).update(is_deleted=True, is_published=False)
        stock_a_before = Product._base_manager.get(pk=self.product_a.pk).stock_quantity
        stock_b_before = Product._base_manager.get(pk=self.product_b.pk).stock_quantity

        req_sd = self._create_request(order_sd, [
            {'order_item_id': oi_b.pk, 'quantity': 1, 'reason': 'No longer needed'},
            {'order_item_id': oi_a.pk, 'quantity': 2, 'reason': 'No longer needed'},
        ])
        ri_map = {r.order_item_id: r for r in req_sd.items.all()}
        approve_return_request(
            return_id=req_sd.pk,
            actor=self.admin,
            item_decisions=[
                {'item_id': ri_map[oi_b.pk].pk, 'accepted_quantity': 1, 'rejected_quantity': 0, 'saleable_quantity': 0, 'is_saleable': False},
                {'item_id': ri_map[oi_a.pk].pk, 'accepted_quantity': 2, 'rejected_quantity': 0, 'saleable_quantity': 1, 'is_saleable': True},
            ],
        )
        self.assertEqual(Product._base_manager.get(pk=self.product_a.pk).stock_quantity, stock_a_before + 1)
        self.assertEqual(Product._base_manager.get(pk=self.product_b.pk).stock_quantity, stock_b_before)

    def test_model_queryset_and_db_constraints_block_unauthorized_mutation(self):
        order = self.make_cod_order(items=[(self.product_b, 1)])
        oi = order.items.get()

        # Unauthorized direct creation blocked
        with self.assertRaises(ValidationError):
            ReturnRequest.objects.create(order=order, customer=self.customer)
        with self.assertRaises(ValidationError):
            ReturnRequest.objects.bulk_create([ReturnRequest(order=order, customer=self.customer)])

        req = self._create_request(order, [{'order_item_id': oi.pk, 'quantity': 1, 'reason': 'No longer needed'}])
        ri = req.items.get()

        with self.assertRaises(ValidationError):
            ReturnRequest.objects.filter(pk=req.pk).update(status=ReturnRequest.Status.APPROVED)
        with self.assertRaises(ValidationError):
            ReturnRequestItem.objects.filter(pk=ri.pk).update(accepted_quantity=1)
        with self.assertRaises(ValidationError):
            req.delete()
        with self.assertRaises(ValidationError):
            ReturnRequest.objects.filter(pk=req.pk).delete()
        with self.assertRaises(ValidationError):
            ri.delete()
        with self.assertRaises(ValidationError):
            ReturnRequestItem.objects.filter(pk=ri.pk).delete()

        req.refund_amount = Decimal('10.00')
        with self.assertRaises(ValidationError):
            req.save()

        ri.accepted_quantity = 1
        with self.assertRaises(ValidationError):
            ri.save()

        # Database constraint: retreq_wallet_credit_consistent
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        UPDATE returns_refunds_returnrequest
                        SET status = %s,
                            decided_at = %s,
                            decided_by_id = %s,
                            wallet_credited = %s,
                            wallet_transaction_id = NULL,
                            refund_amount = %s
                        WHERE id = %s
                        """,
                        ['approved', timezone.now(), self.admin.pk, True, Decimal('0.00'), req.pk],
                    )

    def test_zero_value_refund_skips_wallet_credit_and_preserves_paid_status(self):
        order = self.make_cod_order(items=[(self.product_b, 1)], shipping=Decimal('0.00'))
        oi = order.items.get()
        req = self._create_request(order, [{'order_item_id': oi.pk, 'quantity': 1, 'reason': 'No longer needed'}])
        ri = req.items.get()
        with patch('apps.returns_refunds.return_services._allocate_coupon_shares', return_value={oi.pk: oi.line_total_inclusive}):
            approved = approve_return_request(
                return_id=req.pk,
                actor=self.admin,
                item_decisions=[{
                    'item_id': ri.pk,
                    'accepted_quantity': 1,
                    'rejected_quantity': 0,
                    'saleable_quantity': 0,
                    'is_saleable': False,
                }],
            )
        order.refresh_from_db()
        self.assertEqual(approved.refund_amount, Decimal('0.00'))
        self.assertFalse(approved.wallet_credited)
        self.assertIsNone(approved.wallet_transaction_id)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(
            WalletTransaction.objects.filter(reference_type='return_request', reference_id=str(req.pk)).count(),
            0,
        )

    def test_deterministic_product_lock_order_and_duplicate_restore_guard(self):
        order = self.make_cod_order(items=[(self.product_a, 1), (self.product_b, 1)])
        oi_a = order.items.get(product=self.product_a)
        oi_b = order.items.get(product=self.product_b)
        req = self._create_request(order, [
            {'order_item_id': oi_b.pk, 'quantity': 1, 'reason': 'No longer needed'},
            {'order_item_id': oi_a.pk, 'quantity': 1, 'reason': 'No longer needed'},
        ])
        ri_map = {r.order_item_id: r for r in req.items.all()}
        locked_product_ids = []

        def tracking_restore(**kwargs):
            locked_product_ids.append(kwargs['order_item'].product_id)
            return restore_return_item_inventory_locked(**kwargs)

        with patch('apps.returns_refunds.return_services.restore_return_item_inventory_locked', side_effect=tracking_restore):
            approve_return_request(
                return_id=req.pk,
                actor=self.admin,
                item_decisions=[
                    {'item_id': ri_map[oi_b.pk].pk, 'accepted_quantity': 1, 'rejected_quantity': 0, 'saleable_quantity': 1, 'is_saleable': True},
                    {'item_id': ri_map[oi_a.pk].pk, 'accepted_quantity': 1, 'rejected_quantity': 0, 'saleable_quantity': 1, 'is_saleable': True},
                ],
            )
        self.assertEqual(locked_product_ids, sorted([self.product_a.pk, self.product_b.pk]))

        # Different idempotency key for an already-restored item is rejected
        with self.assertRaises(ValidationError):
            restore_return_item_inventory_locked(
                order_item=oi_a,
                quantity=1,
                actor=self.admin,
                reason='duplicate attempt',
                idempotency_key=uuid4(),
                using='default',
            )


@skipUnlessDBFeature('test_db_allows_multiple_connections')
class ReturnWorkflowConcurrencyTests(ReturnWorkflowFixtureMixin, TransactionTestCase):
    def test_concurrent_duplicate_submission_creates_one_return_request(self):
        order = self.make_cod_order(items=[(self.product_b, 2)])
        oi = order.items.get()
        barrier = Barrier(2)

        def submit(key):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return ('ok', create_return_request(
                    order_id=order.pk,
                    customer=self.customer,
                    items=[{'order_item_id': oi.pk, 'quantity': 1, 'reason': 'No longer needed'}],
                    idempotency_key=key,
                ).pk)
            except ReturnRequestConflictError:
                return ('conflict', None)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, [uuid4(), uuid4()]))

        statuses = sorted(status for status, _ in results)
        self.assertEqual(statuses, ['conflict', 'ok'])
        self.assertEqual(ReturnRequest.objects.filter(order=order).count(), 1)

    def test_concurrent_admin_approval_credits_wallet_and_restores_stock_once(self):
        order = self.make_cod_order(items=[(self.product_b, 2)])
        oi = order.items.get()
        before_stock = Product.objects.get(pk=self.product_b.pk).stock_quantity
        req = create_return_request(
            order_id=order.pk,
            customer=self.customer,
            items=[{'order_item_id': oi.pk, 'quantity': 2, 'reason': 'No longer needed'}],
            idempotency_key=uuid4(),
        )
        ri = req.items.get()
        decision = [{
            'item_id': ri.pk,
            'accepted_quantity': 2,
            'rejected_quantity': 0,
            'saleable_quantity': 2,
            'is_saleable': True,
        }]
        barrier = Barrier(2)

        def approve(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return approve_return_request(
                    return_id=req.pk,
                    actor=self.admin,
                    item_decisions=decision,
                    inspection_notes='OK',
                ).pk
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(approve, [1, 2]))

        self.assertEqual(results, [req.pk, req.pk])
        self.assertEqual(
            WalletTransaction.objects.filter(reference_type='return_request', reference_id=str(req.pk)).count(),
            1,
        )
        self.assertEqual(
            InventoryMovement.objects.filter(
                order_item=oi,
                movement_type=InventoryMovement.Type.SALE_RESTORE,
            ).count(),
            1,
        )
        self.product_b.refresh_from_db()
        self.assertEqual(self.product_b.stock_quantity, before_stock + 2)
