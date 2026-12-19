from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import Address, User
from cart.models import Cart, CartItem
from orders.models import CustomerRefundRequest, Order, OrderStatusHistory
from inventory.models import InventoryMovement, InventoryReservation

from catalog.models import (
    Category,
    CommerceConfiguration,
    Product,
)
from payments.models import PaymentAttempt, Refund
from payments.services import record_verified_online_payment
from orders.services import create_order_from_cart


class CustomerOrderAPITests(TestCase):
    def setUp(self):
        self.customer = self.create_user('api-customer', 'customer')
        self.other_customer = self.create_user('other-customer', 'customer')
        self.admin = self.create_user('api-admin', 'admin')
        self.address = self.create_address(self.customer, 'API Recipient')
        self.other_address = self.create_address(self.other_customer, 'Other Recipient')
        self.category = Category.objects.create(name='Order API Category')
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.product = Product.objects.create(
            name='Order API Table',
            price=Decimal('100.00'),
            category=self.category,
            stock_quantity=8,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        self.cart = Cart.objects.create(customer=self.customer)
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    @staticmethod
    def create_user(username, role):
        return User.objects.create_user(
            username=username,
            email=f'{username}@example.com',
            password='SecurePassword123!',
            role=role,
        )

    @staticmethod
    def create_address(user, name):
        return Address.objects.create(
            user=user,
            full_name=name,
            phone_number='9876543210',
            address_line_1='5 API Street',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )

    @property
    def orders_url(self):
        return reverse('customer-order-list-create')

    def add_to_cart(self, quantity=1):
        return CartItem.objects.create(cart=self.cart, product=self.product, quantity=quantity)

    def checkout(self, payment_method='cod', address_id=None, extra=None):
        payload = {
            'delivery_address_id': address_id or self.address.pk,
            'payment_method': payment_method,
        }
        payload.update(extra or {})
        return self.client.post(self.orders_url, payload, format='json')

    def test_cod_checkout_uses_configured_shipping_and_commits_stock(self):
        self.add_to_cart(quantity=2)

        response = self.checkout()

        self.assertEqual(response.status_code, 201, response.data)
        order = Order.objects.get()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(order.items_subtotal_inclusive, Decimal('200.00'))
        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('250.00'))
        self.assertEqual(self.product.stock_quantity, 6)
        self.assertEqual(order.customer_name_snapshot, 'API Recipient')
        self.assertFalse(self.cart.items.exists())
        self.assertEqual(response.data['order']['items'][0]['quantity'], 2)
        self.assertFalse(PaymentAttempt.objects.filter(order=order).exists())
        self.assertTrue(InventoryMovement.objects.filter(
            order_item__order=order,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
        ).exists())

    def test_checkout_charges_discounted_unit_price_and_snapshots_original_price(self):
        self.product.price = Decimal('100.00')
        self.product.discount_percentage = Decimal('20.00')
        self.product.save()
        self.add_to_cart(quantity=2)

        response = self.checkout(payment_method='razorpay')

        self.assertEqual(response.status_code, 201, response.data)
        order = Order.objects.get()
        item = order.items.get()
        self.assertEqual(order.items_subtotal_inclusive, Decimal('160.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('210.00'))
        self.assertEqual(item.original_unit_price_inclusive, Decimal('100.00'))
        self.assertEqual(item.discount_percentage_snapshot, Decimal('20.00'))
        self.assertEqual(item.unit_price_inclusive, Decimal('80.00'))
        self.assertEqual(item.line_total_inclusive, Decimal('160.00'))

        self.product.price = Decimal('125.00')
        self.product.discount_percentage = Decimal('50.00')
        self.product.save()
        item.refresh_from_db()
        self.assertEqual(item.original_unit_price_inclusive, Decimal('100.00'))
        self.assertEqual(item.discount_percentage_snapshot, Decimal('20.00'))
        self.assertEqual(item.unit_price_inclusive, Decimal('80.00'))
        self.assertEqual(item.line_total_inclusive, Decimal('160.00'))

    def test_cod_checkout_uses_discounted_total_for_payable_amount(self):
        self.product.discount_percentage = Decimal('25.00')
        self.product.save(update_fields=('discount_percentage',))
        self.add_to_cart(quantity=2)

        response = self.checkout(payment_method='cod')

        self.assertEqual(response.status_code, 201, response.data)
        order = Order.objects.get()
        self.assertEqual(order.items_subtotal_inclusive, Decimal('150.00'))
        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('200.00'))
        self.assertEqual(order.items.get().unit_price_inclusive, Decimal('75.00'))
        self.assertEqual(response.data['order']['items'][0]['unit_price_inclusive'], '75.00')

    def test_internal_order_service_uses_configured_shipping_when_omitted(self):
        self.add_to_cart()

        order = create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=Order.PaymentMethod.COD,
        )

        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('150.00'))

    def test_checkout_returns_service_unavailable_when_configuration_is_missing(self):
        self.add_to_cart()
        CommerceConfiguration.objects.all().delete()

        response = self.checkout()

        self.assertEqual(response.status_code, 503)
        self.assertFalse(Order.objects.exists())
        self.assertTrue(self.cart.items.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_razorpay_checkout_creates_pending_order_attempt_and_reservation(self):
        self.add_to_cart(quantity=2)

        response = self.checkout(payment_method='razorpay')

        self.assertEqual(response.status_code, 201, response.data)
        order = Order.objects.get()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('250.00'))
        self.assertEqual(self.product.stock_quantity, 8)
        self.assertEqual(self.product.reserved_quantity, 2)
        self.assertEqual(PaymentAttempt.objects.get(order=order).amount, Decimal('250.00'))
        self.assertEqual(InventoryReservation.objects.get(
            order_item__order=order,
        ).quantity, 2)
        self.assertFalse(self.cart.items.exists())

    def test_checkout_rejects_client_supplied_amounts(self):
        self.add_to_cart()

        response = self.checkout(extra={
            'shipping_amount_inclusive': '0.00',
            'payable_total_inclusive': '1.00',
            'items_subtotal_inclusive': '1.00',
            'discount_percentage': '99.00',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('shipping_amount_inclusive', response.data['errors'])
        self.assertIn('discount_percentage', response.data['errors'])
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_cod_limit_includes_configured_shipping(self):
        self.product.price = Decimal('9950.01')
        self.product.save(update_fields=('price',))
        self.add_to_cart()

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertIn('payment_method', response.data['errors'])
        self.assertFalse(Order.objects.exists())
        self.assertTrue(self.cart.items.exists())

    def test_cod_at_exactly_ten_thousand_is_allowed(self):
        self.product.price = Decimal('9950.00')
        self.product.save(update_fields=('price',))
        self.add_to_cart()

        response = self.checkout()

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            Order.objects.get().payable_total_inclusive,
            Decimal('10000.00'),
        )

    def test_shipping_change_applies_only_to_new_orders(self):
        self.add_to_cart()
        first_response = self.checkout()
        self.assertEqual(first_response.status_code, 201, first_response.data)
        first_order = Order.objects.get(pk=first_response.data['order']['id'])

        admin_client = APIClient()
        admin_client.force_authenticate(self.admin)
        config_response = admin_client.patch(
            reverse('admin-shipping-configuration'),
            {'shipping_amount_inclusive': '73.25'},
            format='json',
        )
        self.assertEqual(config_response.status_code, 200, config_response.data)

        self.add_to_cart()
        second_response = self.checkout()
        self.assertEqual(second_response.status_code, 201, second_response.data)
        second_order = Order.objects.get(pk=second_response.data['order']['id'])

        first_order.refresh_from_db()
        self.assertEqual(first_order.shipping_amount_inclusive, Decimal('50.00'))
        self.assertEqual(first_order.payable_total_inclusive, Decimal('150.00'))
        self.assertEqual(second_order.shipping_amount_inclusive, Decimal('73.25'))
        self.assertEqual(second_order.payable_total_inclusive, Decimal('173.25'))

    def test_empty_cart_is_rejected(self):
        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_foreign_or_missing_saved_address_is_rejected(self):
        self.add_to_cart()

        foreign_response = self.checkout(address_id=self.other_address.pk)
        missing_response = self.checkout(address_id=999999)

        self.assertEqual(foreign_response.status_code, 400)
        self.assertEqual(missing_response.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_inactive_product_is_rejected(self):
        self.add_to_cart()
        self.category.is_active = False
        self.category.save(update_fields=('is_active',))

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_insufficient_stock_is_rejected_without_clearing_cart(self):
        self.product.stock_quantity = 2
        self.product.save(update_fields=('stock_quantity',))
        self.add_to_cart(quantity=3)

        response = self.checkout(payment_method='razorpay')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertTrue(self.cart.items.exists())

    def test_unpublished_product_is_rejected(self):
        self.add_to_cart()
        self.product.is_published = False
        self.product.save(update_fields=('is_published',))

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.product.stock_quantity, 8)

    def test_product_per_order_quantity_limit_is_enforced(self):
        self.add_to_cart(quantity=6)

        response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertTrue(self.cart.items.exists())

    def test_duplicate_checkout_does_not_create_second_order(self):
        self.add_to_cart()

        first = self.checkout()
        second = self.checkout()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(Order.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 7)

    def test_checkout_ledger_failure_rolls_back_order_stock_and_cart(self):
        self.add_to_cart()

        with patch(
            'inventory.services._movement',
            side_effect=ValidationError('Injected ledger failure.'),
        ):
            response = self.checkout()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 8)
        self.assertTrue(self.cart.items.exists())

    def test_customer_can_list_and_retrieve_only_owned_orders(self):
        self.add_to_cart()
        response = self.checkout()
        order_id = response.data['order']['id']

        listing = self.client.get(self.orders_url)
        details = self.client.get(reverse('customer-order-detail', args=(order_id,)))
        history = self.client.get(reverse('customer-order-history', args=(order_id,)))
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.data['orders']), 1)
        self.assertEqual(details.status_code, 200)
        self.assertEqual(details.data['order']['id'], order_id)
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.data['history'][0]['new_status'], Order.Status.CONFIRMED)

        self.client.force_authenticate(self.other_customer)
        foreign_detail = self.client.get(reverse('customer-order-detail', args=(order_id,)))
        foreign_history = self.client.get(reverse('customer-order-history', args=(order_id,)))
        foreign_listing = self.client.get(self.orders_url)
        self.assertEqual(foreign_detail.status_code, 404)
        self.assertEqual(foreign_history.status_code, 404)
        self.assertEqual(foreign_listing.data['orders'], [])

    def test_customer_cannot_cancel_another_customers_order(self):
        order = self.place_cod_order()
        self.client.force_authenticate(self.other_customer)

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertFalse(order.status_history.filter(
            new_status=Order.Status.CANCELLED,
        ).exists())

    def test_only_authenticated_customers_can_access_order_api(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.orders_url).status_code, 401)

        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(self.orders_url).status_code, 403)
        self.assertEqual(self.client.post(self.orders_url, {}, format='json').status_code, 403)

    def place_cod_order(self):
        self.add_to_cart()
        response = self.checkout()
        self.assertEqual(response.status_code, 201, response.data)
        return Order.objects.get(pk=response.data['order']['id'])

    def cancel(self, order, reason, *, explanation=None, idempotency_key=None):
        payload = {
            'reason': reason,
            'idempotency_key': str(idempotency_key or uuid4()),
        }
        if explanation is not None:
            payload['explanation'] = explanation
        return self.client.post(
            reverse('customer-order-cancel', args=(order.pk,)),
            payload,
            format='json',
        )

    def test_all_five_approved_cancellation_reasons_are_accepted_and_audited(self):
        valid_reasons = (
            'Ordered by mistake',
            'Found a better price',
            'Delivery taking too long',
            'No longer needed',
            'Other',
        )
        for reason in valid_reasons:
            with self.subTest(reason=reason):
                order = self.place_cod_order()
                explanation = 'Room layout changed' if reason == 'Other' else None
                response = self.cancel(order, reason, explanation=explanation)

                self.assertEqual(response.status_code, 200, response.data)
                cancelled = Order.objects.get(pk=order.pk)
                expected_reason = (
                    'Other\nExplanation: Room layout changed'
                    if reason == 'Other'
                    else reason
                )
                self.assertEqual(cancelled.status, Order.Status.CANCELLED)
                self.assertEqual(cancelled.cancellation_reason, expected_reason)
                history = cancelled.status_history.get(new_status=Order.Status.CANCELLED)
                self.assertEqual(history.reason, expected_reason)
                self.assertEqual(self.product.stock_quantity, 8)

    def test_arbitrary_cancellation_reason_is_rejected(self):
        order = self.place_cod_order()

        response = self.cancel(order, 'Please accept any text')

        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertFalse(order.status_history.filter(new_status=Order.Status.CANCELLED).exists())

    def test_other_requires_a_nonblank_explanation(self):
        order_without_explanation = self.place_cod_order()
        missing = self.cancel(order_without_explanation, 'Other')
        self.assertEqual(missing.status_code, 400)
        self.assertIn('explanation', missing.data['errors'])
        order_without_explanation.refresh_from_db()
        self.assertEqual(order_without_explanation.status, Order.Status.CONFIRMED)

        order_with_spaces = self.place_cod_order()
        whitespace = self.cancel(order_with_spaces, 'Other', explanation=' \t  ')
        self.assertEqual(whitespace.status_code, 400)
        self.assertIn('explanation', whitespace.data['errors'])
        order_with_spaces.refresh_from_db()
        self.assertEqual(order_with_spaces.status, Order.Status.CONFIRMED)

    def test_other_explanation_is_trimmed_and_recorded_in_order_history(self):
        order = self.place_cod_order()

        response = self.cancel(order, 'Other', explanation='  Changed my mind  ')

        self.assertEqual(response.status_code, 200, response.data)
        expected = 'Other\nExplanation: Changed my mind'
        self.assertEqual(response.data['order']['cancellation_reason'], expected)
        history = OrderStatusHistory.objects.get(
            order=order,
            new_status=Order.Status.CANCELLED,
        )
        self.assertEqual(history.reason, expected)

    def test_optional_explanation_for_standard_reason_is_not_required(self):
        order = self.place_cod_order()

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['order']['cancellation_reason'], 'No longer needed')

    def test_customer_cancellation_is_rejected_after_shipment_handoff(self):
        order = self.place_cod_order()
        order.transition_to(
            Order.Status.PROCESSING,
            actor=self.admin,
            idempotency_key=uuid4(),
        )
        order.transition_to(
            Order.Status.SHIPPED,
            actor=self.admin,
            idempotency_key=uuid4(),
        )

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SHIPPED)
        self.assertFalse(order.status_history.filter(new_status=Order.Status.CANCELLED).exists())

    def test_customer_can_cancel_while_processing_before_shipment_handoff(self):
        order = self.place_cod_order()
        order.transition_to(
            Order.Status.PROCESSING,
            actor=self.admin,
            idempotency_key=uuid4(),
        )

        response = self.cancel(order, 'No longer needed')

        self.assertEqual(response.status_code, 200, response.data)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

    def test_replayed_customer_cancellation_does_not_duplicate_restoration(self):
        order = self.place_cod_order()
        key = uuid4()

        first = self.cancel(order, 'Ordered by mistake', idempotency_key=key)
        replay = self.cancel(order, 'Ordered by mistake', idempotency_key=key)

        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(
            OrderStatusHistory.objects.filter(
                order=order,
                new_status=Order.Status.CANCELLED,
            ).count(),
            1,
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 8)

    def test_cancelling_pending_online_order_releases_reservation_without_refund(self):
        self.add_to_cart()
        response = self.checkout(payment_method='razorpay')
        order = Order.objects.get(pk=response.data['order']['id'])

        cancelled = self.cancel(order, 'No longer needed')

        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        self.product.refresh_from_db()
        reservation = InventoryReservation.objects.get(order_item__order=order)
        self.assertEqual(self.product.stock_quantity, 8)
        self.assertEqual(self.product.reserved_quantity, 0)
        self.assertEqual(reservation.status, InventoryReservation.Status.RELEASED)
        self.assertFalse(Refund.objects.filter(order=order).exists())

    def test_cancelling_paid_online_order_creates_wallet_request_and_restores_stock(self):
        self.add_to_cart()
        response = self.checkout(payment_method='razorpay')
        order = Order.objects.get(pk=response.data['order']['id'])
        record_verified_online_payment(
            order_id=order.pk,
            provider_reference='api-test-capture-1',
            provider_event_id='api-test-event-1',
        )

        cancelled = self.cancel(order, 'Ordered by mistake')

        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.product.stock_quantity, 8)
        refund_request = CustomerRefundRequest.objects.get(order=order)
        self.assertEqual(refund_request.amount, order.payable_total_inclusive)
        self.assertEqual(refund_request.status, CustomerRefundRequest.Status.PENDING_REVIEW)
        self.assertFalse(Refund.objects.filter(order=order).exists())

