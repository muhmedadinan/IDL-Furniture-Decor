from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.addresses.models import Address
from apps.auth.models import User
from apps.category.models import Category
from apps.orders.models import Order, OrderItem, OrderStatusHistory

from apps.products.constants import MAX_COD_ORDER_TOTAL
from apps.products.models import (
    Product,
)


class OrderModelTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='order-customer',
            email='order-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='order-admin',
            email='order-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Order Recipient',
            phone_number='9876543210',
            address_line_1='12 Test Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        self.category = Category.objects.create(name='Order Model Category')
        self.product = Product.objects.create(
            name='Order Snapshot Chair',
            price=Decimal('1250.00'),
            category=self.category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )

    def create_order(
        self,
        *,
        method=Order.PaymentMethod.RAZORPAY,
        status=None,
        payment_status=None,
        subtotal=Decimal('2500.00'),
        shipping=Decimal('100.00'),
    ):
        is_cod = method == Order.PaymentMethod.COD
        if is_cod:
            self.product.price = subtotal
            self.product.save(update_fields=['price'])
            return self.create_cod_order_with_items(
                subtotal=subtotal,
                shipping=shipping,
                items=[{
                    'product': self.product,
                    'product_name_snapshot': self.product.name,
                    'unit_price_inclusive': subtotal,
                    'quantity': 1,
                    'line_total_inclusive': subtotal,
                }],
            )
        return Order.objects.create(
            customer=self.customer,
            delivery_address=self.address,
            customer_name_snapshot=self.address.full_name,
            customer_mobile_snapshot=self.address.phone_number,
            delivery_address_line_1_snapshot=self.address.address_line_1,
            delivery_address_line_2_snapshot=self.address.address_line_2,
            delivery_city_snapshot=self.address.city,
            delivery_state_snapshot=self.address.state,
            delivery_postal_code_snapshot=self.address.postal_code,
            delivery_country_snapshot=self.address.country,
            status=status or Order.Status.PENDING_PAYMENT,
            payment_method=method,
            payment_status=payment_status or Order.PaymentStatus.PENDING,
            items_subtotal_inclusive=subtotal,
            shipping_amount_inclusive=shipping,
            payable_total_inclusive=subtotal + shipping,
        )

    def create_cod_order_with_items(self, *, items, subtotal, shipping=Decimal('0.00')):
        return Order.objects.create_cod_order_with_items(
            customer=self.customer,
            delivery_address=self.address,
            customer_name_snapshot=self.address.full_name,
            customer_mobile_snapshot=self.address.phone_number,
            delivery_address_line_1_snapshot=self.address.address_line_1,
            delivery_address_line_2_snapshot=self.address.address_line_2,
            delivery_city_snapshot=self.address.city,
            delivery_state_snapshot=self.address.state,
            delivery_postal_code_snapshot=self.address.postal_code,
            delivery_country_snapshot=self.address.country,
            payment_method=Order.PaymentMethod.COD,
            items_subtotal_inclusive=subtotal,
            shipping_amount_inclusive=shipping,
            payable_total_inclusive=subtotal + shipping,
            items=items,
        )

    def add_item(self, order, *, quantity=2, unit_price=Decimal('1250.00')):
        return OrderItem.objects.create(
            order=order,
            product=self.product,
            product_name_snapshot=self.product.name,
            original_unit_price_inclusive=self.product.price,
            discount_percentage_snapshot=Decimal('0.00'),
            unit_price_inclusive=unit_price,
            quantity=quantity,
            line_total_inclusive=unit_price * quantity,
        )

    def test_order_stores_customer_address_and_gst_inclusive_amount_snapshots(self):
        order = self.create_order()
        self.add_item(order)

        self.assertEqual(order.customer, self.customer)
        self.assertEqual(order.delivery_address, self.address)
        self.assertEqual(order.customer_name_snapshot, 'Order Recipient')
        self.assertEqual(order.customer_mobile_snapshot, '9876543210')
        self.assertEqual(order.delivery_city_snapshot, 'Kochi')
        self.assertEqual(order.items_subtotal_inclusive, Decimal('2500.00'))
        self.assertEqual(order.shipping_amount_inclusive, Decimal('100.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('2600.00'))
        self.assertEqual(order.currency, 'INR')
        created_event = order.status_history.get(previous_status__isnull=True)
        self.assertEqual(created_event.actor, self.customer)
        self.assertEqual(created_event.actor_type, OrderStatusHistory.ActorType.CUSTOMER)

    def test_order_snapshots_survive_address_and_product_changes(self):
        order = self.create_order()
        item = self.add_item(order)

        self.address.full_name = 'Updated Recipient'
        self.address.phone_number = '9000000000'
        self.address.address_line_1 = '99 New Road'
        self.address.save()
        self.product.name = 'Renamed Chair'
        self.product.price = Decimal('1800.00')
        self.product.save()

        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(order.customer_name_snapshot, 'Order Recipient')
        self.assertEqual(order.customer_mobile_snapshot, '9876543210')
        self.assertEqual(order.delivery_address_line_1_snapshot, '12 Test Road')
        self.assertEqual(item.product_name_snapshot, 'Order Snapshot Chair')
        self.assertEqual(item.original_unit_price_inclusive, Decimal('1250.00'))
        self.assertEqual(item.discount_percentage_snapshot, Decimal('0.00'))
        self.assertEqual(item.unit_price_inclusive, Decimal('1250.00'))
        self.assertEqual(item.line_total_inclusive, Decimal('2500.00'))

    def test_order_creation_rejects_contact_snapshots_not_matching_saved_address(self):
        valid = self.create_order()
        invalid = Order.objects.get(pk=valid.pk)
        invalid.pk = None
        invalid.order_number = uuid4()
        invalid.customer_name_snapshot = 'Client supplied name'

        with self.assertRaises(ValidationError):
            invalid.save(force_insert=True)
        self.assertEqual(Order.objects.count(), 1)

    def test_order_address_can_be_deleted_without_losing_delivery_snapshot(self):
        order = self.create_order()
        self.address.delete()

        order.refresh_from_db()
        self.assertIsNone(order.delivery_address)
        self.assertEqual(order.delivery_address_line_1_snapshot, '12 Test Road')
        self.assertEqual(order.customer_name_snapshot, 'Order Recipient')

    def test_cod_boundary_is_allowed_and_amount_above_boundary_is_rejected(self):
        self.assertEqual(MAX_COD_ORDER_TOTAL, Decimal('10000.00'))
        order = self.create_order(
            method=Order.PaymentMethod.COD,
            subtotal=Decimal('9900.00'),
            shipping=Decimal('100.00'),
        )
        self.assertEqual(order.payable_total_inclusive, MAX_COD_ORDER_TOTAL)
        self.assertEqual(order.status, Order.Status.CONFIRMED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertIsNotNone(order.confirmed_at)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 4)
        confirmation = order.status_history.order_by('-created_at', '-id').first()
        self.assertEqual(confirmation.new_status, Order.Status.CONFIRMED)
        self.assertIsNone(confirmation.previous_status)
        self.assertEqual(confirmation.actor_type, OrderStatusHistory.ActorType.CUSTOMER)
        self.assertIn('automatically confirmed', confirmation.reason)
        self.assertEqual(order.status_history.count(), 1)

        with self.assertRaises(ValidationError):
            self.create_order(
                method=Order.PaymentMethod.COD,
                subtotal=Decimal('10000.01'),
                shipping=Decimal('0.00'),
            )

    def test_database_rejects_cod_total_above_limit_and_inconsistent_order_total(self):
        invalid_cod = Order(
            customer=self.customer,
            customer_name_snapshot='Order Recipient',
            customer_mobile_snapshot='9876543210',
            delivery_address_line_1_snapshot='12 Test Road',
            delivery_city_snapshot='Kochi',
            delivery_state_snapshot='Kerala',
            delivery_postal_code_snapshot='682001',
            delivery_country_snapshot='India',
            status=Order.Status.CONFIRMED,
            payment_method=Order.PaymentMethod.COD,
            payment_status=Order.PaymentStatus.PENDING,
            confirmed_at=timezone.now(),
            items_subtotal_inclusive=Decimal('10000.01'),
            shipping_amount_inclusive=Decimal('0.00'),
            payable_total_inclusive=Decimal('10000.01'),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(Order.objects.all(), [invalid_cod])

        invalid_total = Order(
            customer=self.customer,
            customer_name_snapshot='Order Recipient',
            customer_mobile_snapshot='9876543210',
            delivery_address_line_1_snapshot='12 Test Road',
            delivery_city_snapshot='Kochi',
            delivery_state_snapshot='Kerala',
            delivery_postal_code_snapshot='682001',
            delivery_country_snapshot='India',
            status=Order.Status.PENDING_PAYMENT,
            payment_method=Order.PaymentMethod.RAZORPAY,
            payment_status=Order.PaymentStatus.PENDING,
            items_subtotal_inclusive=Decimal('100.00'),
            shipping_amount_inclusive=Decimal('10.00'),
            payable_total_inclusive=Decimal('111.00'),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(Order.objects.all(), [invalid_total])

    def test_database_constraints_reject_confirmation_and_cod_payment_mismatches(self):
        valid = self.create_order()

        unconfirmed_timestamp = Order.objects.get(pk=valid.pk)
        unconfirmed_timestamp.pk = None
        unconfirmed_timestamp.order_number = uuid4()
        unconfirmed_timestamp.status = Order.Status.CONFIRMED
        unconfirmed_timestamp.confirmed_at = None
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(Order.objects.all(), [unconfirmed_timestamp])

        false_online_payment = Order.objects.get(pk=valid.pk)
        false_online_payment.pk = None
        false_online_payment.order_number = uuid4()
        false_online_payment.payment_status = Order.PaymentStatus.PAID
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(Order.objects.all(), [false_online_payment])

        unpaid_confirmed_online = Order.objects.get(pk=valid.pk)
        unpaid_confirmed_online.pk = None
        unpaid_confirmed_online.order_number = uuid4()
        unpaid_confirmed_online.status = Order.Status.CONFIRMED
        unpaid_confirmed_online.confirmed_at = timezone.now()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(Order.objects.all(), [unpaid_confirmed_online])

        cod_order = self.create_order(method=Order.PaymentMethod.COD, subtotal=Decimal('1250.00'))
        missing_collection_audit = Order.objects.get(pk=cod_order.pk)
        missing_collection_audit.pk = None
        missing_collection_audit.order_number = uuid4()
        missing_collection_audit.payment_status = Order.PaymentStatus.PAID
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(Order.objects.all(), [missing_collection_audit])

        whitespace_cancellation = Order.objects.get(pk=valid.pk)
        whitespace_cancellation.pk = None
        whitespace_cancellation.order_number = uuid4()
        whitespace_cancellation.status = Order.Status.CANCELLED
        whitespace_cancellation.cancellation_reason = ' \t\n '
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(Order.objects.all(), [whitespace_cancellation])

        whitespace_history = OrderStatusHistory(
            order=valid,
            previous_status=Order.Status.PENDING_PAYMENT,
            new_status=Order.Status.CANCELLED,
            actor=self.customer,
            actor_type=OrderStatusHistory.ActorType.CUSTOMER,
            reason_code='cancelled',
            reason=' \t\n ',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(
                    OrderStatusHistory.objects.all(),
                    [whitespace_history],
                )

    def test_online_payment_must_remain_pending_until_verified_flow_exists(self):
        for payment_status in (Order.PaymentStatus.AUTHORIZED, Order.PaymentStatus.PAID):
            with self.subTest(payment_status=payment_status):
                with self.assertRaises(ValidationError):
                    self.create_order(payment_status=payment_status)

    def test_order_item_quantity_and_line_amount_are_validated_and_constrained(self):
        order = self.create_order(subtotal=Decimal('500.00'), shipping=Decimal('0.00'))
        invalid = OrderItem(
            order=order,
            product=self.product,
            product_name_snapshot='Snapshot Chair',
            original_unit_price_inclusive=Decimal('250.00'),
            discount_percentage_snapshot=Decimal('0.00'),
            unit_price_inclusive=Decimal('250.00'),
            quantity=2,
            line_total_inclusive=Decimal('499.99'),
        )
        with self.assertRaises(ValidationError):
            invalid.full_clean()

        invalid.line_total_inclusive = Decimal('500.00')
        invalid.quantity = 6
        with self.assertRaises(ValidationError):
            invalid.full_clean()

        invalid.quantity = 2
        invalid.line_total_inclusive = Decimal('499.99')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                models.QuerySet.bulk_create(OrderItem.objects.all(), [invalid])

    def test_confirmed_order_item_snapshots_cannot_be_changed_or_deleted(self):
        order = self.create_order(
            method=Order.PaymentMethod.COD,
            subtotal=Decimal('2500.00'),
            shipping=Decimal('0.00'),
        )
        item = order.items.get()
        self.assertIsNotNone(order.confirmed_at)

        item.quantity = 1
        with self.assertRaises(ValidationError):
            item.save()
        with self.assertRaises(ValidationError):
            OrderItem.objects.filter(pk=item.pk).update(quantity=1)
        with self.assertRaises(ValidationError):
            item.delete()
        with self.assertRaises(ValidationError):
            OrderItem.objects.filter(pk=item.pk).delete()

    def test_cod_multi_product_creation_saves_items_in_product_id_order(self):
        self.product.price = Decimal('1250.00')
        self.product.save(update_fields=['price'])
        second_product = Product.objects.create(
            name='Order Snapshot Table',
            price=Decimal('500.00'),
            category=self.category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        order = self.create_cod_order_with_items(
            subtotal=Decimal('1750.00'),
            items=[
                {
                    'product': second_product,
                    'product_name_snapshot': second_product.name,
                    'unit_price_inclusive': second_product.price,
                    'quantity': 1,
                    'line_total_inclusive': second_product.price,
                },
                {
                    'product': self.product,
                    'product_name_snapshot': self.product.name,
                    'unit_price_inclusive': self.product.price,
                    'quantity': 1,
                    'line_total_inclusive': self.product.price,
                },
            ],
        )
        saved_product_ids = list(order.items.order_by('id').values_list('product_id', flat=True))
        self.assertEqual(saved_product_ids, sorted(saved_product_ids))

    def test_address_and_product_foreign_keys_are_protected_or_set_null_as_intended(self):
        order = self.create_order()
        item = self.add_item(order)

        with self.assertRaises(ProtectedError):
            models.Model.delete(self.product)
        with self.assertRaises(ValidationError):
            order.delete()

        item.delete()
        # Order rows remain historical records even when they have no child lines.
        with self.assertRaises(ValidationError):
            order.delete()

    def test_customer_can_cancel_before_handoff_with_reason_and_history(self):
        order = self.create_order()
        self.add_item(order)
        key = uuid4()

        cancelled = order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Customer no longer needs the item.',
            idempotency_key=key,
        )

        self.assertEqual(cancelled.status, Order.Status.CANCELLED)
        self.assertEqual(cancelled.cancellation_reason, 'Customer no longer needs the item.')
        event = cancelled.status_history.order_by('-id').first()
        self.assertEqual(event.previous_status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(event.new_status, Order.Status.CANCELLED)
        self.assertEqual(event.actor, self.customer)
        self.assertEqual(event.reason, cancelled.cancellation_reason)

    def test_cancellation_requires_reason_and_customer_cannot_cancel_after_handoff(self):
        order = self.create_order(method=Order.PaymentMethod.COD, subtotal=Decimal('1250.00'))
        with self.assertRaises(ValidationError):
            order.transition_to(
                Order.Status.CANCELLED,
                actor=self.customer,
                reason=' ',
                idempotency_key=uuid4(),
            )
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CONFIRMED)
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
        with self.assertRaises(ValidationError):
            order.transition_to(
                Order.Status.CANCELLED,
                actor=self.customer,
                reason='Too late',
                idempotency_key=uuid4(),
            )

    def test_orders_cannot_transition_to_expired_via_transition_to(self):
        order = self.create_order()
        with self.assertRaises(ValidationError):
            order.transition_to(
                Order.Status.EXPIRED,
                actor=self.admin,
                idempotency_key=uuid4(),
            )

        with self.assertRaises(ValidationError):
            order.transition_to(
                Order.Status.EXPIRED,
                source=OrderStatusHistory.ActorType.SYSTEM,
                idempotency_key=uuid4(),
            )
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertIsNone(order.expired_at)

    def test_cod_collection_requires_admin_at_delivery_and_is_idempotently_audited(self):
        order = self.create_order(method=Order.PaymentMethod.COD, subtotal=Decimal('1250.00'))
        key = uuid4()
        with self.assertRaises(ValidationError):
            order.record_cod_collection(actor=self.admin, idempotency_key=key)
        with self.assertRaises(ValidationError):
            order.record_cod_collection(actor=self.customer, idempotency_key=key)

        for status in (Order.Status.PROCESSING, Order.Status.SHIPPED, Order.Status.OUT_FOR_DELIVERY):
            order = order.transition_to(
                status,
                actor=self.admin,
                idempotency_key=uuid4(),
            )

        paid = order.record_cod_collection(actor=self.admin, idempotency_key=key)
        self.assertEqual(paid.payment_status, Order.PaymentStatus.PAID)
        self.assertIsNotNone(paid.cod_collected_at)
        self.assertEqual(paid.cod_collected_by, self.admin)
        self.assertEqual(paid.cod_collection_idempotency_key, key)
        self.assertEqual(
            paid.record_cod_collection(actor=self.admin, idempotency_key=key).pk,
            paid.pk,
        )
        with self.assertRaises(ValidationError):
            paid.record_cod_collection(actor=self.admin, idempotency_key=uuid4())

    def test_history_actor_is_protected_from_deletion(self):
        order = self.create_order(method=Order.PaymentMethod.COD, subtotal=Decimal('1250.00'))
        processing_order = order.transition_to(
            Order.Status.PROCESSING,
            actor=self.admin,
            idempotency_key=uuid4(),
        )
        history = processing_order.status_history.get(new_status=Order.Status.PROCESSING)
        self.assertEqual(history.actor, self.admin)
        self.assertEqual(history.actor_type, OrderStatusHistory.ActorType.ADMIN)

        with self.assertRaises(ProtectedError):
            self.admin.delete()
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())
        processing_order.refresh_from_db()
        self.assertEqual(processing_order.status, Order.Status.PROCESSING)

        shipped_order = processing_order.transition_to(
            Order.Status.SHIPPED,
            actor=self.admin,
            idempotency_key=uuid4(),
        )
        with self.assertRaises(ValidationError):
            shipped_order.transition_to(
                Order.Status.CANCELLED,
                actor=self.customer,
                reason='Too late',
                idempotency_key=uuid4(),
            )

    def test_status_history_is_append_only_and_transition_is_idempotent(self):
        order = self.create_order()
        self.add_item(order)
        key = uuid4()
        first = order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Changed my mind.',
            idempotency_key=key,
        )
        second = order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Changed my mind.',
            idempotency_key=key,
        )
        self.assertEqual(first.status, second.status)
        self.assertEqual(order.status_history.count(), 2)
        for conflicting_request in (
            {'actor': self.customer, 'reason': 'A different reason.'},
            {'actor': self.admin, 'reason': 'Changed my mind.'},
            {
                'actor': self.customer,
                'reason': 'Changed my mind.',
                'payment_status': Order.PaymentStatus.PAID,
            },
        ):
            with self.assertRaises(ValidationError):
                order.transition_to(
                    Order.Status.CANCELLED,
                    idempotency_key=key,
                    **conflicting_request,
                )

        event = order.status_history.order_by('-id').first()
        event.reason = 'Edited history'
        with self.assertRaises(ValidationError):
            event.save()
        with self.assertRaises(ValidationError):
            order.status_history.update(reason='Edited history')
        with self.assertRaises(ValidationError):
            event.delete()

    def test_cod_order_is_auto_confirmed_without_admin_approval(self):
        cod_order = self.create_order(
            method=Order.PaymentMethod.COD,
            subtotal=Decimal('1250.00'),
            shipping=Decimal('0.00'),
        )
        self.assertEqual(cod_order.status, Order.Status.CONFIRMED)
        self.assertEqual(cod_order.payment_status, Order.PaymentStatus.PENDING)
        self.assertIsNotNone(cod_order.confirmed_at)
        with self.assertRaises(ValidationError):
            cod_order.transition_to(
                Order.Status.CONFIRMED,
                actor=self.admin,
                idempotency_key=uuid4(),
            )

        other = self.create_order()
        with self.assertRaises(ValidationError):
            other.transition_to(
                Order.Status.CONFIRMED,
                actor=self.admin,
                payment_status=Order.PaymentStatus.PAID,
                idempotency_key=uuid4(),
            )
        with self.assertRaises(ValidationError):
            other.transition_to(
                Order.Status.CONFIRMED,
                source=OrderStatusHistory.ActorType.PROVIDER,
                payment_status=Order.PaymentStatus.PAID,
                idempotency_key=uuid4(),
            )

    def test_admin_cannot_confirm_unpaid_online_order(self):
        order = self.create_order(method=Order.PaymentMethod.RAZORPAY)
        history_count_before = order.status_history.count()

        with self.assertRaises(ValidationError):
            order.transition_to(
                Order.Status.CONFIRMED,
                actor=self.admin,
                idempotency_key=uuid4(),
            )

        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertIsNone(order.confirmed_at)
        self.assertEqual(order.status_history.count(), history_count_before)
        self.assertFalse(order.status_history.filter(new_status=Order.Status.CONFIRMED).exists())

    def test_cod_order_locks_line_total_offer_snapshot_and_survives_offer_changes(self):
        from datetime import timedelta
        from apps.offers.models import Offer
        from apps.orders.services import create_cod_order_with_items

        now = timezone.now()
        self.product.price = Decimal('1000.00')
        self.product.discount_percentage = Decimal('10.00')
        self.product.save(update_fields=['price', 'discount_percentage'])
        offer = Offer.objects.create(
            name='Festive Table Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('100.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(self.product)

        order = create_cod_order_with_items(
            customer=self.customer,
            delivery_address=self.address,
            items=[{'product': self.product, 'quantity': 3}],
            shipping_amount_inclusive=Decimal('100.00'),
        )
        item = OrderItem.objects.get(order=order)
        self.assertEqual(order.items_subtotal_inclusive, Decimal('2400.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('2500.00'))
        self.assertEqual(item.original_unit_price_inclusive, Decimal('1000.00'))
        self.assertEqual(item.discount_percentage_snapshot, Decimal('10.00'))
        self.assertEqual(item.offer_discount_inclusive_snapshot, Decimal('300.00'))
        self.assertEqual(item.offer_id_snapshot, offer.pk)
        self.assertEqual(item.offer_name_snapshot, 'Festive Table Offer')
        self.assertEqual(item.unit_price_inclusive, Decimal('800.00'))
        self.assertEqual(item.line_total_inclusive, Decimal('2400.00'))

        # Mutating/deactivating the live Offer must not invalidate or alter the snapshot.
        offer.name = 'Changed Offer'
        offer.discount_value = Decimal('500.00')
        offer.is_active = False
        offer.save(update_fields=['name', 'discount_value', 'is_active'])
        item.refresh_from_db()
        item.full_clean()
        self.assertEqual(item.offer_name_snapshot, 'Festive Table Offer')
        self.assertEqual(item.offer_discount_inclusive_snapshot, Decimal('300.00'))
        self.assertEqual(item.line_total_inclusive, Decimal('2400.00'))

    def test_order_item_clean_validates_offer_discount_snapshot(self):
        self.product.price = Decimal('1000.00')
        self.product.discount_percentage = Decimal('10.00')
        self.product.save(update_fields=['price', 'discount_percentage'])
        order = self.create_order(
            method=Order.PaymentMethod.RAZORPAY,
            subtotal=Decimal('1800.00'),
            shipping=Decimal('0.00'),
        )

        negative = OrderItem(
            order=order,
            product=self.product,
            product_name_snapshot=self.product.name,
            original_unit_price_inclusive=Decimal('1000.00'),
            discount_percentage_snapshot=Decimal('10.00'),
            offer_discount_inclusive_snapshot=Decimal('-1.00'),
            unit_price_inclusive=Decimal('900.00'),
            quantity=2,
            line_total_inclusive=Decimal('1800.00'),
        )
        with self.assertRaises(ValidationError) as ctx:
            negative.clean()
        self.assertIn('offer_discount_inclusive_snapshot', ctx.exception.message_dict)

        excessive = OrderItem(
            order=order,
            product=self.product,
            product_name_snapshot=self.product.name,
            original_unit_price_inclusive=Decimal('1000.00'),
            discount_percentage_snapshot=Decimal('10.00'),
            offer_discount_inclusive_snapshot=Decimal('1800.00'),
            unit_price_inclusive=Decimal('0.01'),
            quantity=2,
            line_total_inclusive=Decimal('0.02'),
        )
        with self.assertRaises(ValidationError) as ctx:
            excessive.clean()
        self.assertIn('offer_discount_inclusive_snapshot', ctx.exception.message_dict)

        mismatched = OrderItem(
            order=order,
            product=self.product,
            product_name_snapshot=self.product.name,
            original_unit_price_inclusive=Decimal('1000.00'),
            discount_percentage_snapshot=Decimal('10.00'),
            offer_discount_inclusive_snapshot=Decimal('100.00'),
            unit_price_inclusive=Decimal('900.00'),
            quantity=2,
            line_total_inclusive=Decimal('1800.00'),
        )
        with self.assertRaises(ValidationError) as ctx:
            mismatched.clean()
        self.assertIn('unit_price_inclusive', ctx.exception.message_dict)

    def test_cod_limit_uses_post_offer_total(self):
        from datetime import timedelta
        from apps.offers.models import Offer
        from apps.orders.services import create_cod_order_with_items

        self.product.price = Decimal('10500.00')
        self.product.discount_percentage = Decimal('0.00')
        self.product.save(update_fields=['price', 'discount_percentage'])

        with self.assertRaises(ValidationError):
            create_cod_order_with_items(
                customer=self.customer,
                delivery_address=self.address,
                items=[{'product': self.product, 'quantity': 1}],
                shipping_amount_inclusive=Decimal('0.00'),
            )

        now = timezone.now()
        offer = Offer.objects.create(
            name='COD Drop Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('700.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(self.product)

        order = create_cod_order_with_items(
            customer=self.customer,
            delivery_address=self.address,
            items=[{'product': self.product, 'quantity': 1}],
            shipping_amount_inclusive=Decimal('0.00'),
        )
        item = OrderItem.objects.get(order=order)
        self.assertEqual(order.items_subtotal_inclusive, Decimal('9800.00'))
        self.assertEqual(order.payable_total_inclusive, Decimal('9800.00'))
        self.assertEqual(item.offer_discount_inclusive_snapshot, Decimal('700.00'))
