from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import Address, User
from cart.models import Cart, CartItem
from catalog.models import Category, CommerceConfiguration, Product
from orders.models import Order
from inventory.models import InventoryMovement
from inventory.services import move_inventory_to_restricted_bucket, release_restricted_inventory
from orders.services import create_order_from_cart

class InventoryServiceTests(TestCase):
    def setUp(self):
        self.customer = self.make_customer('inventory-customer')
        self.address = self.make_address(self.customer)
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.category = Category.objects.create(name='Inventory Service Category')
        self.product = Product.objects.create(
            name='Inventory Service Chair',
            price=Decimal('1250.00'),
            category=self.category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        self.cart = Cart.objects.create(customer=self.customer)

    @staticmethod
    def make_customer(suffix):
        return User.objects.create_user(
            username=suffix,
            email=f'{suffix}@example.com',
            password='CustomerPassword123!',
            role='customer',
        )

    @staticmethod
    def make_address(customer):
        return Address.objects.create(
            user=customer,
            full_name='Inventory Recipient',
            phone_number='9876543210',
            address_line_1='4 Stock Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )

    def add_to_cart(self, product=None, quantity=1):
        return CartItem.objects.create(
            cart=self.cart,
            product=product or self.product,
            quantity=quantity,
        )

    def create_from_cart(self, method, shipping=Decimal('0.00')):
        return create_order_from_cart(
            customer=self.customer,
            delivery_address=self.address,
            payment_method=method,
            shipping_amount_inclusive=shipping,
        )

    def test_restricted_inventory_is_excluded_from_available_stock_and_can_be_released(self):
        move_inventory_to_restricted_bucket(
            product_id=self.product.pk,
            quantity=2,
            bucket='quarantined_quantity',
            reason='Inspection hold',
            idempotency_key=uuid4(),
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 3)
        move_inventory_to_restricted_bucket(
            product_id=self.product.pk,
            quantity=1,
            bucket='non_saleable_quantity',
            reason='Damaged packaging',
            idempotency_key=uuid4(),
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 2)
        release_restricted_inventory(
            product_id=self.product.pk,
            quantity=1,
            bucket='quarantined_quantity',
            reason='Inspection passed',
            idempotency_key=uuid4(),
        )
        self.product.refresh_from_db()
        self.assertEqual(self.product.available_stock, 3)

    def test_database_rejects_restricted_buckets_above_physical_stock(self):
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product._base_manager.filter(pk=self.product.pk).update(
                    quarantined_quantity=6,
                )

    def test_database_accepts_opening_balance_and_rejects_invalid_movement_shape(self):
        from django.db import IntegrityError, transaction

        opening = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.STOCK_RECEIPT,
            quantity=5,
            physical_delta=5,
            reason_code='inventory_opening_balance',
        )
        InventoryMovement._base_manager.bulk_create([opening])
        self.assertTrue(InventoryMovement.objects.filter(
            movement_type=InventoryMovement.Type.STOCK_RECEIPT,
            reason_code='inventory_opening_balance',
            product=self.product,
        ).exists())

        valid_reduction = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.STOCK_ADJUSTMENT,
            quantity=1,
            physical_delta=-1,
            reason_code='admin_stock_adjustment',
        )
        InventoryMovement._base_manager.bulk_create([valid_reduction])

        invalid_positive_adjustment = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.STOCK_ADJUSTMENT,
            quantity=1,
            physical_delta=1,
            reason_code='positive_adjustment',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([invalid_positive_adjustment])

        unsupported_disposition = InventoryMovement(
            product=self.product,
            movement_type='disposition',
            quantity=1,
            physical_delta=-1,
            reason_code='unsupported_disposition',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([unsupported_disposition])

        invalid = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
            quantity=2,
            physical_delta=2,
            reason_code='invalid_sale',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([invalid])

        missing_reservation_link = InventoryMovement(
            product=self.product,
            movement_type=InventoryMovement.Type.RESERVATION_HOLD,
            quantity=1,
            reserved_delta=1,
            reason_code='invalid_reservation',
            order_item_id=None,
            reservation_id=None,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                InventoryMovement._base_manager.bulk_create([missing_reservation_link])

    def test_admin_stock_adjustments_record_actor_and_reject_reserved_stock_consumption(self):
        admin = User.objects.create_user(
            username='inventory-admin',
            email='inventory-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        client = APIClient()
        client.force_authenticate(admin)
        url = f'/api/admin/products/{self.product.pk}/'

        increased = client.patch(url, {'stock_quantity': 7}, format='json')
        self.assertEqual(increased.status_code, 200, increased.data)
        receipt = InventoryMovement.objects.get(
            product=self.product,
            reason_code='admin_stock_adjustment',
            physical_delta=2,
        )
        self.assertEqual(receipt.actor_id, admin.pk)
        self.assertEqual(receipt.movement_type, InventoryMovement.Type.STOCK_RECEIPT)

        reduced = client.patch(url, {'stock_quantity': 6}, format='json')
        self.assertEqual(reduced.status_code, 200, reduced.data)
        adjustment = InventoryMovement.objects.get(
            product=self.product,
            reason_code='admin_stock_adjustment',
            physical_delta=-1,
        )
        self.assertEqual(adjustment.actor_id, admin.pk)
        self.assertEqual(adjustment.movement_type, InventoryMovement.Type.STOCK_ADJUSTMENT)

        self.add_to_cart(quantity=3)
        self.create_from_cart(Order.PaymentMethod.RAZORPAY)
        self.product.refresh_from_db()
        before_count = InventoryMovement.objects.filter(product=self.product).count()
        rejected = client.patch(url, {'stock_quantity': 2}, format='json')
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('stock_quantity', rejected.data['errors'])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 6)
        self.assertEqual(self.product.reserved_quantity, 3)
        self.assertEqual(InventoryMovement.objects.filter(product=self.product).count(), before_count)

    def test_failed_admin_stock_adjustment_rolls_back_product_and_ledger(self):
        admin = User.objects.create_user(
            username='inventory-admin-rollback',
            email='inventory-admin-rollback@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        client = APIClient()
        client.force_authenticate(admin)
        before_count = InventoryMovement.objects.filter(product=self.product).count()
        with patch.object(
            InventoryMovement,
            'save',
            side_effect=ValidationError('forced ledger failure'),
        ):
            response = client.patch(
                f'/api/admin/products/{self.product.pk}/',
                {'stock_quantity': 9},
                format='json',
            )
        self.assertEqual(response.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 5)
        self.assertEqual(InventoryMovement.objects.filter(product=self.product).count(), before_count)
