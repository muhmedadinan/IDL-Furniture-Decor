from decimal import Decimal
from importlib import import_module
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User

from apps.cart.serializers import serialize_cart
from apps.cart.models import Cart, CartItem
from apps.orders.models import CommerceConfiguration, OrderItem
from apps.category.models import Category
from apps.products.models import Product
from apps.products.pricing import calculate_product_price, discounted_price_expression
from apps.products.serializers import ProductSerializer
from apps.payments.tests.helpers import create_legacy_pending_order


class ProductPricingTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Discount Test Category')
        self.client = APIClient()

    def make_product(self, name, price='100.00', discount='0.00', **kwargs):
        return Product.objects.create(
            name=name,
            price=Decimal(price),
            discount_percentage=Decimal(discount),
            category=self.category,
            stock_quantity=10,
            is_published=True,
            **kwargs,
        )

    def test_discount_defaults_to_zero_and_model_rejects_out_of_range_values(self):
        product = Product.objects.create(
            name='Default Discount Product',
            price=Decimal('100.00'),
            category=self.category,
        )
        self.assertEqual(product.discount_percentage, Decimal('0.00'))

        for value in (Decimal('-0.01'), Decimal('100.00'), Decimal('125.00')):
            with self.subTest(value=value):
                product.discount_percentage = value
                with self.assertRaises(ValidationError):
                    product.save()

    def test_database_constraint_rejects_out_of_range_discount(self):
        product = self.make_product('Database Discount Constraint')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product._base_manager.filter(pk=product.pk).update(
                    discount_percentage=Decimal('100.00'),
                )

    def test_product_serializer_accepts_zero_and_99_but_rejects_invalid_values(self):
        base = {
            'name': 'Serializer Discount Product',
            'price': '100.00',
            'category': self.category.pk,
            'stock_quantity': 1,
        }
        for value in ('0.00', '99.00'):
            serializer = ProductSerializer(data={**base, 'discount_percentage': value})
            self.assertTrue(serializer.is_valid(), serializer.errors)
        for value in ('-0.01', '99.001', '100.00', '100.01'):
            serializer = ProductSerializer(data={**base, 'discount_percentage': value})
            self.assertFalse(serializer.is_valid())
            self.assertIn('discount_percentage', serializer.errors)

    def test_price_calculation_uses_decimal_half_even_rounding(self):
        self.assertEqual(
            calculate_product_price('100.00', '0.00').selling_price,
            Decimal('100.00'),
        )
        self.assertEqual(
            calculate_product_price('10000.00', '20.00').selling_price,
            Decimal('8000.00'),
        )
        self.assertEqual(
            calculate_product_price('100.05', '50.00').selling_price,
            Decimal('50.02'),
        )
        self.assertEqual(
            calculate_product_price('100.07', '50.00').selling_price,
            Decimal('50.04'),
        )
        with self.assertRaises(ValueError):
            calculate_product_price('10.00', '100.00')

    def test_database_price_annotation_matches_decimal_calculation(self):
        test_values = (
            ('Half-even down', '100.05', '50.00'),
            ('Half-even up', '100.07', '50.00'),
            ('Ninety-nine percent', '1234.56', '99.00'),
            ('No discount', '99.99', '0.00'),
        )
        products = [
            self.make_product(name, price=price, discount=discount)
            for name, price, discount in test_values
        ]
        annotated = Product.objects.filter(pk__in=[item.pk for item in products]).annotate(
            calculated_selling_price=discounted_price_expression(),
        )
        actual = {item.pk: item.calculated_selling_price for item in annotated}
        for product in products:
            with self.subTest(product=product.name):
                self.assertEqual(
                    actual[product.pk],
                    calculate_product_price(
                        product.price,
                        product.discount_percentage,
                    ).selling_price,
                )

    def test_public_listing_filters_and_sorts_by_discounted_selling_price(self):
        expensive_original = self.make_product(
            'Large Discount Product', price='200.00', discount='60.00',
        )
        cheaper_original = self.make_product(
            'Small Discount Product', price='100.00', discount='0.00',
        )

        response = self.client.get('/api/products/', {'sort': 'price_asc'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['id'] for item in response.data['products']],
            [expensive_original.pk, cheaper_original.pk],
        )
        discounted = response.data['products'][0]
        self.assertEqual(discounted['price'], '200.00')
        self.assertEqual(discounted['discount_percentage'], '60.00')
        self.assertEqual(discounted['selling_price'], '80.00')
        self.assertEqual(discounted['savings_per_unit'], '120.00')

        detail = self.client.get(f'/api/products/{expensive_original.slug}/')
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data['product']['selling_price'], '80.00')
        self.assertEqual(detail.data['product']['price'], '200.00')

        filtered = self.client.get('/api/products/', {'min_price': '90.00', 'max_price': '110.00'})
        self.assertEqual(
            [item['id'] for item in filtered.data['products']],
            [cheaper_original.pk],
        )

    def test_admin_product_api_accepts_discount_but_customer_cannot_set_it(self):
        admin = User.objects.create_user(
            username='discount-admin',
            email='discount-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        customer = User.objects.create_user(
            username='discount-customer',
            email='discount-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        product = self.make_product('Admin Discount Product')
        self.client.force_authenticate(admin)
        response = self.client.patch(
            reverse('admin-product-detail', args=[product.pk]),
            {'discount_percentage': '25.00'},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual(product.discount_percentage, Decimal('25.00'))
        self.assertEqual(response.data['product']['selling_price'], '75.00')

        self.client.force_authenticate(customer)
        customer_response = self.client.patch(
            reverse('admin-product-detail', args=[product.pk]),
            {'discount_percentage': '0.00'},
            format='json',
        )
        self.assertEqual(customer_response.status_code, 403)
        product.refresh_from_db()
        self.assertEqual(product.discount_percentage, Decimal('25.00'))

    def test_cart_unit_and_subtotal_use_discounted_price(self):
        customer = User.objects.create_user(
            username='discount-cart-customer',
            email='discount-cart-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        product = self.make_product('Cart Discount Product', discount='12.50')
        cart = Cart.objects.create(customer=customer)
        CartItem.objects.create(cart=cart, product=product, quantity=3)

        data = serialize_cart(cart)

        self.assertEqual(data['total'], '262.50')
        self.assertEqual(data['items'][0]['unit_price'], '87.50')
        self.assertEqual(data['items'][0]['item_subtotal'], '262.50')
        self.assertEqual(data['items'][0]['product']['price'], '100.00')
        self.assertEqual(data['items'][0]['product']['selling_price'], '87.50')


class ProductDiscountMigrationTests(TransactionTestCase):
    """Exercise 0014's historical backfill without reversing app transfers."""

    def setUp(self):
        self.customer = User.objects.create_user(
            username='discount-migration-customer',
            email='discount-migration-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Snapshot Recipient',
            phone_number='9876543210',
            address_line_1='1 Snapshot Street',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        self.category = Category.objects.create(name='Snapshot Migration Category')
        self.product = Product.objects.create(
            name='Snapshot Migration Product',
            price=Decimal('100.00'),
            discount_percentage=Decimal('20.00'),
            category=self.category,
            stock_quantity=2,
            is_published=True,
        )
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        cart = Cart.objects.create(customer=self.customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)
        order = create_legacy_pending_order(
            customer=self.customer,
            address=self.address,
            product=self.product,
            quantity=1,
            shipping=Decimal('50.00'),
        )
        item = order.items.get()
        self.item_id = item.pk
        self.assertEqual(item.unit_price_inclusive, Decimal('80.00'))

        migration_name = '0014_product_discounts_order_price_snapshots'
        historical_apps = MigrationExecutor(connection).loader.project_state([
            ('catalog', migration_name),
        ]).apps
        HistoricalProduct = historical_apps.get_model('catalog', 'Product')
        HistoricalProduct.objects.using(connection.alias).filter(pk=self.product.pk).update(
            price=Decimal('999.00'),
        )
        OrderItem._base_manager.filter(pk=self.item_id).update(
            original_unit_price_inclusive=Decimal('1.00'),
            discount_percentage_snapshot=Decimal('99.00'),
        )
        migration = import_module(f'apps.products.migrations.{migration_name}')
        migration.backfill_order_item_price_snapshots(
            historical_apps,
            SimpleNamespace(connection=connection),
        )

    def test_backfill_uses_legacy_charged_price_and_does_not_read_product_price(self):
        item = OrderItem.objects.get(pk=self.item_id)
        self.assertEqual(item.original_unit_price_inclusive, Decimal('80.00'))
        self.assertEqual(item.discount_percentage_snapshot, Decimal('0.00'))
        self.assertEqual(item.unit_price_inclusive, Decimal('80.00'))
        self.assertEqual(item.line_total_inclusive, Decimal('80.00'))



