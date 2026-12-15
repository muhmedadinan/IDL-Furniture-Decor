from decimal import Decimal
from io import BytesIO
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from cloudinary.exceptions import NotFound
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, close_old_connections, connections, models, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.test.utils import override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from accounts.models import User
from .constants import (
    MAX_CART_ITEM_QUANTITY,
    MAX_PRODUCT_IMAGES,
    MAX_PRODUCT_IMAGE_SIZE,
)
from .models import (
    Cart,
    CartItem,
    Category,
    Product,
    ProductImage,
    Wishlist,
    WishlistItem,
)
from .serializers import (
    ProductImageMetadataUpdateSerializer,
    ProductImageSerializer,
    ProductSerializer,
)

LOCAL_TEST_STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}

CLOUDINARY_TEST_STORAGES = {
    'default': {'BACKEND': 'common.storage.CloudinaryImageStorage'},
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}


class CategoryModelTests(TestCase):
    def test_category_creation_saves_expected_fields(self):
        category = Category.objects.create(
            name='Living Room',
            description='Furniture for living spaces.',
        )

        self.assertEqual(category.name, 'Living Room')
        self.assertEqual(category.description, 'Furniture for living spaces.')
        self.assertTrue(category.is_active)
        self.assertFalse(category.is_deleted)
        self.assertIsNotNone(category.created_at)
        self.assertIsNotNone(category.updated_at)

    def test_slug_is_generated_from_name(self):
        category = Category.objects.create(name='  Living Room & Decor  ')

        self.assertEqual(category.name, 'Living Room & Decor')
        self.assertEqual(category.slug, 'living-room-decor')

    def test_slug_is_regenerated_when_category_name_changes(self):
        category = Category.objects.create(name='Living Room')

        category.name = 'Modern Living Room'
        category.save(update_fields=['name'])
        category.refresh_from_db()

        self.assertEqual(category.name, 'Modern Living Room')
        self.assertEqual(category.slug, 'modern-living-room')

    def test_description_update_retains_existing_slug(self):
        category = Category.objects.create(
            name='Living Room',
            slug='living-room-furniture',
        )

        category.description = 'Updated description.'
        category.save(update_fields=['description'])
        category.refresh_from_db()

        self.assertEqual(category.description, 'Updated description.')
        self.assertEqual(category.slug, 'living-room-furniture')

    def test_renamed_category_gets_unique_slug_when_generated_slug_collides(self):
        Category.objects.create(name='Reserved', slug='modern-living-room')
        category = Category.objects.create(name='Living Room')

        category.name = 'Modern Living Room'
        category.save(update_fields=['name'])
        category.refresh_from_db()

        self.assertEqual(category.slug, 'modern-living-room-2')

    def test_renamed_category_does_not_reuse_soft_deleted_slug(self):
        reserved = Category.objects.create(name='Reserved', slug='modern-living-room')
        reserved.delete()
        category = Category.objects.create(name='Living Room')

        category.name = 'Modern Living Room'
        category.save(update_fields=['name'])
        category.refresh_from_db()

        self.assertEqual(category.slug, 'modern-living-room-2')

    def test_generated_slug_gets_unique_suffix_after_soft_deletion(self):
        original = Category.objects.create(name='Living Room')
        original.delete()

        replacement = Category.objects.create(name='Living Room')

        self.assertEqual(original.slug, 'living-room')
        self.assertEqual(replacement.slug, 'living-room-2')

    def test_category_names_are_unique_case_insensitively_when_not_deleted(self):
        Category.objects.create(name='Furniture')

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Category.objects.create(name='fUrNiTuRe', slug='other-furniture')

    def test_slug_is_globally_unique(self):
        Category.objects.create(name='Living Room', slug='home-furniture')

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Category.objects.create(name='Bedroom', slug='home-furniture')

    def test_soft_delete_preserves_database_record(self):
        category = Category.objects.create(name='Dining Room')

        category.delete()

        stored_category = Category.objects.get(pk=category.pk)
        self.assertTrue(stored_category.is_deleted)
        self.assertFalse(stored_category.is_active)

    def test_instance_delete_is_blocked_by_published_product(self):
        category = Category.objects.create(name='Published Product Category')
        Product.objects.create(
            name='Published Product',
            price=Decimal('100.00'),
            category=category,
            is_published=True,
            stock_quantity=0,
        )

        with self.assertRaises(ValidationError):
            category.delete()

        category.refresh_from_db()
        self.assertFalse(category.is_deleted)
        self.assertTrue(category.is_active)

    def test_queryset_delete_is_blocked_by_unpublished_product(self):
        category = Category.objects.create(name='Unpublished Product Category')
        Product.objects.create(
            name='Unpublished Product',
            price=Decimal('100.00'),
            category=category,
            is_published=False,
            stock_quantity=0,
        )

        with self.assertRaises(ValidationError):
            Category.objects.filter(pk=category.pk).delete()

        category.refresh_from_db()
        self.assertFalse(category.is_deleted)
        self.assertTrue(category.is_active)

    def test_queryset_update_cannot_bypass_product_dependency_protection(self):
        category = Category.objects.create(name='Direct Update Category')
        Product.objects.create(
            name='Direct Update Product',
            price=Decimal('100.00'),
            category=category,
        )

        with self.assertRaises(ValidationError):
            Category.objects.filter(pk=category.pk).update(is_deleted=True)

        category.refresh_from_db()
        self.assertFalse(category.is_deleted)
        self.assertTrue(category.is_active)

    def test_instance_save_cannot_bypass_product_dependency_protection(self):
        category = Category.objects.create(name='Save Category')
        Product.objects.create(
            name='Save Product',
            price=Decimal('100.00'),
            category=category,
        )
        category.is_deleted = True

        with self.assertRaises(ValidationError):
            category.save(update_fields=['is_deleted'])

        category.refresh_from_db()
        self.assertFalse(category.is_deleted)
        self.assertTrue(category.is_active)

    def test_category_deletion_succeeds_when_only_soft_deleted_products_reference_it(self):
        category = Category.objects.create(name='Archived Product Category')
        product = Product.objects.create(
            name='Archived Product',
            price=Decimal('100.00'),
            category=category,
            is_published=True,
        )
        product.delete()

        category.delete()
        category.refresh_from_db()

        self.assertTrue(category.is_deleted)
        self.assertFalse(category.is_active)

    def test_product_cannot_be_created_with_a_soft_deleted_category(self):
        category = Category.objects.create(name='Deleted Category')
        category.delete()

        with self.assertRaises(ValidationError):
            Product.objects.create(
                name='Late Product',
                price=Decimal('100.00'),
                category=category,
            )

    def test_queryset_delete_soft_deletes_records(self):
        category = Category.objects.create(name='Lighting')

        deleted_count, deleted_objects = Category.objects.filter(pk=category.pk).delete()

        self.assertEqual(deleted_count, 1)
        self.assertIn(Category._meta.label, deleted_objects)
        self.assertTrue(Category.objects.filter(pk=category.pk, is_deleted=True).exists())

    def test_slug_cannot_be_reused_after_soft_deletion(self):
        original = Category.objects.create(name='Bedroom', slug='bedroom-furniture')
        original.delete()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Category.objects.create(name='Guest Bedroom', slug='bedroom-furniture')

    def test_soft_deleted_category_cannot_be_restored_or_activated(self):
        category = Category.objects.create(name='Office')
        category.delete()
        category.refresh_from_db()

        category.is_deleted = False
        with self.assertRaises(ValidationError):
            category.save()

        with self.assertRaises(ValidationError):
            Category.objects.filter(pk=category.pk).update(is_active=True)

        category.refresh_from_db()
        self.assertTrue(category.is_deleted)
        self.assertFalse(category.is_active)


class ProductModelTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Living Room')

    def create_product(self, **kwargs):
        values = {
            'name': 'Lounge Chair',
            'price': Decimal('1250.00'),
            'category': self.category,
        }
        values.update(kwargs)
        return Product.objects.create(**values)

    def test_product_creation_uses_inr_decimal_price_and_expected_defaults(self):
        product = self.create_product(name='  Lounge Chair  ')

        self.assertEqual(product.name, 'Lounge Chair')
        self.assertEqual(product.price, Decimal('1250.00'))
        self.assertEqual(product._meta.get_field('price').max_digits, 12)
        self.assertEqual(product._meta.get_field('price').decimal_places, 2)
        self.assertEqual(product.stock_quantity, 0)
        self.assertEqual(product.maximum_quantity_per_customer, MAX_CART_ITEM_QUANTITY)
        self.assertFalse(product.is_published)
        self.assertFalse(product.is_deleted)
        self.assertIsNotNone(product.created_at)
        self.assertIsNotNone(product.updated_at)

    def test_price_must_be_positive_and_stock_must_be_nonnegative(self):
        product = Product(
            name='Invalid Price',
            price=Decimal('0.00'),
            category=self.category,
        )
        with self.assertRaises(ValidationError):
            product.full_clean()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(
                    name='Zero Price',
                    price=Decimal('0.00'),
                    category=self.category,
                )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(
                    name='Negative Stock',
                    price=Decimal('1.00'),
                    stock_quantity=-1,
                    category=self.category,
                )

    def test_maximum_quantity_per_customer_is_between_one_and_global_limit(self):
        self.assertEqual(MAX_CART_ITEM_QUANTITY, 99)
        for limit in (1, MAX_CART_ITEM_QUANTITY):
            product = self.create_product(
                name=f'Quantity Limit Product {limit}',
                maximum_quantity_per_customer=limit,
            )
            self.assertEqual(product.maximum_quantity_per_customer, limit)

        for limit in (0, MAX_CART_ITEM_QUANTITY + 1):
            with self.subTest(limit=limit):
                product = Product(
                    name=f'Invalid Quantity Limit {limit}',
                    price=Decimal('12.00'),
                    category=self.category,
                    maximum_quantity_per_customer=limit,
                )
                with self.assertRaises(ValidationError):
                    product.full_clean()
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        product.save()

    def test_name_is_required_trimmed_and_unique_case_insensitively(self):
        self.create_product(name='  Side Table  ')
        duplicate = Product(
            name='side table',
            price=Decimal('25.00'),
            category=self.category,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                duplicate.save()

        with self.assertRaises(ValidationError):
            Product.objects.create(name='   ', price=Decimal('25.00'), category=self.category)

    def test_slug_is_generated_and_updated_when_name_changes(self):
        product = self.create_product(name='Oak Side Table')
        self.assertEqual(product.slug, 'oak-side-table')

        product.name = 'Modern Oak Side Table'
        product.save(update_fields=['name'])
        product.refresh_from_db()
        self.assertEqual(product.slug, 'modern-oak-side-table')

        product.description = 'Solid oak table.'
        product.save(update_fields=['description'])
        product.refresh_from_db()
        self.assertEqual(product.slug, 'modern-oak-side-table')

    def test_slug_collision_suffix_checks_soft_deleted_products(self):
        reserved = self.create_product(name='Reserved Item', slug='modern-oak-table')
        reserved.delete()
        product = self.create_product(name='Oak Table')

        product.name = 'Modern Oak Table'
        product.save(update_fields=['name'])
        product.refresh_from_db()

        self.assertEqual(product.slug, 'modern-oak-table-2')

    def test_slug_collision_suffix_checks_existing_products(self):
        self.create_product(name='Reserved Item', slug='modern-oak-table')
        product = self.create_product(name='Oak Table')

        product.name = 'Modern Oak Table'
        product.save(update_fields=['name'])
        product.refresh_from_db()

        self.assertEqual(product.slug, 'modern-oak-table-2')

    def test_product_requires_a_category_and_protects_physical_category_deletion(self):
        product = Product(name='No Category', price=Decimal('10.00'))
        with self.assertRaises(ValidationError):
            product.full_clean()

        self.create_product()
        with self.assertRaises(ProtectedError):
            models.Model.delete(self.category)

    def test_inactive_category_cannot_be_assigned_to_a_new_product(self):
        self.category.is_active = False
        self.category.save(update_fields=['is_active'])

        with self.assertRaises(ValidationError) as raised:
            self.create_product(name='Inactive Category Product')

        self.assertIn('category', raised.exception.message_dict)

    def test_product_cannot_be_reassigned_to_an_inactive_category(self):
        product = self.create_product(name='Reassign Category Product')
        inactive_category = Category.objects.create(
            name='Inactive Destination',
            is_active=False,
        )
        product.category = inactive_category

        with self.assertRaises(ValidationError) as raised:
            product.save()

        self.assertIn('category', raised.exception.message_dict)
        product.refresh_from_db()
        self.assertEqual(product.category, self.category)

    def test_product_soft_delete_keeps_record_and_slug_and_prevents_restore(self):
        product = self.create_product(is_published=True)
        slug = product.slug

        product.delete()
        product.refresh_from_db()

        self.assertTrue(product.is_deleted)
        self.assertFalse(product.is_published)
        self.assertEqual(product.slug, slug)
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

        product.is_deleted = False
        with self.assertRaises(ValidationError):
            product.save()


class CartModelTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='cart-customer-one',
            email='cart-customer-one@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='cart-customer-two',
            email='cart-customer-two@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.category = Category.objects.create(name='Cart Products')
        self.product = Product.objects.create(
            name='Cart Product',
            price=Decimal('100.00'),
            category=self.category,
        )

    def test_cart_creation_has_customer_relationship_and_timestamps(self):
        cart = Cart.objects.create(customer=self.customer)

        self.assertEqual(cart.customer, self.customer)
        self.assertEqual(self.customer.cart, cart)
        self.assertIsNotNone(cart.created_at)
        self.assertIsNotNone(cart.updated_at)

    def test_customer_can_have_only_one_cart(self):
        Cart.objects.create(customer=self.customer)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Cart.objects.create(customer=self.customer)

    def test_cart_item_relationships_and_timestamps(self):
        cart = Cart.objects.create(customer=self.customer)
        item = CartItem.objects.create(cart=cart, product=self.product, quantity=2)

        self.assertEqual(item.cart, cart)
        self.assertEqual(cart.items.get(), item)
        self.assertEqual(item.product, self.product)
        self.assertEqual(self.product.cart_items.get(), item)
        self.assertIsNotNone(item.created_at)
        self.assertIsNotNone(item.updated_at)
        cart_price_fields = {'price', 'subtotal', 'total'}
        cart_fields = {field.name for field in Cart._meta.fields}
        item_fields = {field.name for field in CartItem._meta.fields}
        self.assertTrue(cart_price_fields.isdisjoint(cart_fields | item_fields))

    def test_duplicate_product_is_rejected_within_one_cart(self):
        cart = Cart.objects.create(customer=self.customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CartItem.objects.create(cart=cart, product=self.product, quantity=2)

    def test_same_product_can_be_added_to_different_customer_carts(self):
        first_cart = Cart.objects.create(customer=self.customer)
        second_cart = Cart.objects.create(customer=self.other_customer)

        first_item = CartItem.objects.create(cart=first_cart, product=self.product, quantity=1)
        second_item = CartItem.objects.create(cart=second_cart, product=self.product, quantity=3)

        self.assertNotEqual(first_item.pk, second_item.pk)
        self.assertEqual(first_item.product, second_item.product)

    def test_quantity_must_be_greater_than_zero(self):
        cart = Cart.objects.create(customer=self.customer)

        for quantity in (0, -1):
            with self.subTest(quantity=quantity):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        CartItem.objects.create(
                            cart=cart,
                            product=self.product,
                            quantity=quantity,
                        )

    def test_product_cannot_be_physically_deleted_while_in_a_cart(self):
        cart = Cart.objects.create(customer=self.customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)

        with self.assertRaises(ProtectedError):
            models.Model.delete(self.product)

    def test_quantity_limit_is_shared_and_99_is_allowed(self):
        self.assertEqual(MAX_CART_ITEM_QUANTITY, 99)
        cart = Cart.objects.create(customer=self.customer)
        item = CartItem.objects.create(
            cart=cart,
            product=self.product,
            quantity=MAX_CART_ITEM_QUANTITY,
        )

        self.assertEqual(item.quantity, 99)


class WishlistModelTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='wishlist-customer-one',
            email='wishlist-customer-one@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='wishlist-customer-two',
            email='wishlist-customer-two@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.category = Category.objects.create(name='Wishlist Products')
        self.product = Product.objects.create(
            name='Wishlist Product One',
            price=Decimal('100.00'),
            category=self.category,
        )
        self.other_product = Product.objects.create(
            name='Wishlist Product Two',
            price=Decimal('125.00'),
            category=self.category,
        )

    def test_wishlist_creation_has_customer_relationship_and_timestamps(self):
        wishlist = Wishlist.objects.create(customer=self.customer)

        self.assertEqual(wishlist.customer, self.customer)
        self.assertEqual(self.customer.wishlist, wishlist)
        self.assertIsNotNone(wishlist.created_at)
        self.assertIsNotNone(wishlist.updated_at)

    def test_customer_can_have_only_one_wishlist(self):
        Wishlist.objects.create(customer=self.customer)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Wishlist.objects.create(customer=self.customer)

    def test_wishlist_can_contain_multiple_items_and_populates_timestamp(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        first_item = WishlistItem.objects.create(
            wishlist=wishlist,
            product=self.product,
        )
        second_item = WishlistItem.objects.create(
            wishlist=wishlist,
            product=self.other_product,
        )

        self.assertEqual(list(wishlist.items.order_by('id')), [first_item, second_item])
        self.assertEqual(first_item.product, self.product)
        self.assertEqual(self.product.wishlist_items.get(), first_item)
        self.assertIsNotNone(first_item.created_at)

    def test_duplicate_product_is_rejected_within_one_wishlist(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                WishlistItem.objects.create(wishlist=wishlist, product=self.product)

    def test_same_product_can_be_saved_to_different_customer_wishlists(self):
        first_wishlist = Wishlist.objects.create(customer=self.customer)
        second_wishlist = Wishlist.objects.create(customer=self.other_customer)

        first_item = WishlistItem.objects.create(
            wishlist=first_wishlist,
            product=self.product,
        )
        second_item = WishlistItem.objects.create(
            wishlist=second_wishlist,
            product=self.product,
        )

        self.assertNotEqual(first_item.pk, second_item.pk)
        self.assertEqual(first_item.product, second_item.product)

    def test_physical_product_deletion_is_protected_while_wishlisted(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        with self.assertRaises(ProtectedError):
            models.Model.delete(self.product)

    def test_deleting_wishlist_cascades_to_its_items(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        WishlistItem.objects.create(wishlist=wishlist, product=self.other_product)

        wishlist.delete()

        self.assertFalse(WishlistItem.objects.filter(wishlist_id=wishlist.pk).exists())

    def test_wishlist_models_do_not_store_price_or_stock(self):
        for model in (Wishlist, WishlistItem):
            with self.subTest(model=model.__name__):
                field_names = {field.name for field in model._meta.fields}
                self.assertTrue({'price', 'stock', 'stock_quantity'}.isdisjoint(field_names))


class CartAPITests(TestCase):
    cart_url = '/api/cart/'
    items_url = '/api/cart/items/'

    def setUp(self):
        self.customer = User.objects.create_user(
            username='cart-api-customer',
            email='cart-api-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='cart-api-other',
            email='cart-api-other@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='cart-api-admin',
            email='cart-api-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.category = Category.objects.create(name='Cart API Category')
        self.product = Product.objects.create(
            name='Cart API Product',
            price=Decimal('12.50'),
            category=self.category,
            stock_quantity=8,
            is_published=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    def add_item(self, product_id=None, quantity=1, **extra):
        payload = {'product_id': product_id or self.product.id, 'quantity': quantity, **extra}
        return self.client.post(self.items_url, payload, format='json')

    def test_anonymous_access_is_rejected(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.cart_url)
        self.assertEqual(response.status_code, 401)

    def test_admin_access_is_rejected(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get(self.cart_url)
        self.assertEqual(response.status_code, 403)

    def test_get_creates_and_returns_only_the_authenticated_customers_cart(self):
        response = self.client.get(self.cart_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['cart']['items'], [])
        self.assertEqual(Cart.objects.get(customer=self.customer).id, response.data['cart']['id'])
        self.assertFalse(Cart.objects.filter(customer=self.other_customer).exists())

    def test_add_product_returns_authoritative_price_subtotal_and_total(self):
        response = self.add_item(quantity=2)

        self.assertEqual(response.status_code, 200)
        cart = response.data['cart']
        item = cart['items'][0]
        self.assertEqual(item['product']['id'], self.product.id)
        self.assertEqual(item['unit_price'], '12.50')
        self.assertEqual(item['quantity'], 2)
        self.assertEqual(item['product']['maximum_quantity_per_customer'], 99)
        self.assertEqual(item['item_subtotal'], '25.00')
        self.assertEqual(cart['total'], '25.00')

    def test_cart_uses_available_stock_for_validation_and_availability(self):
        self.add_item(quantity=1)
        Product._base_manager.filter(pk=self.product.pk).update(
            reserved_quantity=7,
        )

        cart_response = self.client.get(self.cart_url)
        self.assertEqual(
            cart_response.data['cart']['items'][0]['product']['availability'],
            'in_stock',
        )
        rejected = self.add_item(quantity=2)
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('available stock', rejected.data['errors']['quantity'][0])

        Product._base_manager.filter(pk=self.product.pk).update(
            reserved_quantity=8,
        )
        out_of_stock_cart = self.client.get(self.cart_url)
        self.assertEqual(
            out_of_stock_cart.data['cart']['items'][0]['product']['availability'],
            'out_of_stock',
        )
        self.assertEqual(self.add_item().status_code, 400)

    def test_cart_response_includes_customer_safe_product_image_data(self):
        with tempfile.TemporaryDirectory() as media_directory:
            with override_settings(
                MEDIA_ROOT=media_directory,
                STORAGES=LOCAL_TEST_STORAGES,
            ):
                image_data = BytesIO()
                Image.new('RGB', (120, 120), color=(30, 30, 30)).save(
                    image_data,
                    format='JPEG',
                )
                ProductImage.objects.create(
                    product=self.product,
                    image=SimpleUploadedFile(
                        'cart-image.jpg', image_data.getvalue(), content_type='image/jpeg',
                    ),
                    alt_text='Cart product image',
                    is_primary=True,
                )

                response = self.add_item()

        self.assertEqual(response.status_code, 200)
        image = response.data['cart']['items'][0]['product']['images'][0]
        self.assertEqual(image['alt_text'], 'Cart product image')
        self.assertTrue(image['image'])

    def test_adding_existing_product_increments_quantity_without_duplicate(self):
        self.assertEqual(self.add_item(quantity=2).status_code, 200)
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        response = self.add_item(quantity=3)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(CartItem.objects.filter(cart__customer=self.customer).count(), 1)
        self.assertEqual(response.data['cart']['items'][0]['quantity'], 5)
        self.assertFalse(WishlistItem.objects.filter(
            wishlist=wishlist,
            product=self.product,
        ).exists())

    def test_successful_add_removes_only_the_current_customers_matching_wishlist_item(self):
        customer_wishlist = Wishlist.objects.create(customer=self.customer)
        other_wishlist = Wishlist.objects.create(customer=self.other_customer)
        another_product = Product.objects.create(
            name='Another Cart API Product',
            price=Decimal('20.00'),
            category=self.category,
            stock_quantity=3,
            is_published=True,
        )
        matching_item = WishlistItem.objects.create(
            wishlist=customer_wishlist,
            product=self.product,
        )
        other_customer_item = WishlistItem.objects.create(
            wishlist=other_wishlist,
            product=self.product,
        )
        unrelated_item = WishlistItem.objects.create(
            wishlist=customer_wishlist,
            product=another_product,
        )

        response = self.add_item()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertTrue(CartItem.objects.filter(
            cart__customer=self.customer,
            product=self.product,
        ).exists())
        self.assertFalse(WishlistItem.objects.filter(pk=matching_item.pk).exists())
        self.assertTrue(WishlistItem.objects.filter(pk=other_customer_item.pk).exists())
        self.assertTrue(WishlistItem.objects.filter(pk=unrelated_item.pk).exists())

    def test_failed_add_keeps_the_customers_wishlist_item(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        self.product.stock_quantity = 0
        self.product.save(update_fields=['stock_quantity'])

        response = self.add_item()

        self.assertEqual(response.status_code, 400)
        self.assertTrue(WishlistItem.objects.filter(pk=item.pk).exists())
        self.assertFalse(CartItem.objects.filter(
            cart__customer=self.customer,
            product=self.product,
        ).exists())

    def test_add_validates_resulting_quantity_against_maximum_and_stock(self):
        self.assertEqual(self.add_item(quantity=6).status_code, 200)
        too_many = self.add_item(quantity=3)
        self.assertEqual(too_many.status_code, 400)
        self.assertIn('quantity', too_many.data['errors'])

        self.product.stock_quantity = 100
        self.product.save(update_fields=['stock_quantity'])
        max_exceeded = self.add_item(quantity=94)
        self.assertEqual(max_exceeded.status_code, 400)

    def test_add_enforces_custom_limit_including_existing_cart_quantity(self):
        self.product.maximum_quantity_per_customer = 3
        self.product.save(update_fields=('maximum_quantity_per_customer',))

        added = self.add_item(quantity=2)
        self.assertEqual(added.status_code, 200)
        self.assertEqual(
            added.data['cart']['items'][0]['product']['maximum_quantity_per_customer'],
            3,
        )

        allowed_to_limit = self.add_item(quantity=1)
        self.assertEqual(allowed_to_limit.status_code, 200)
        self.assertEqual(allowed_to_limit.data['cart']['items'][0]['quantity'], 3)

        beyond_limit = self.add_item(quantity=1)
        self.assertEqual(beyond_limit.status_code, 400)
        self.assertIn('quantity', beyond_limit.data['errors'])
        self.assertEqual(CartItem.objects.get(cart__customer=self.customer).quantity, 3)

    def test_update_enforces_custom_limit_but_allows_reduction(self):
        self.product.maximum_quantity_per_customer = 3
        self.product.save(update_fields=('maximum_quantity_per_customer',))
        self.add_item(quantity=2)
        item = CartItem.objects.get(cart__customer=self.customer)

        rejected = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 4}, format='json',
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('quantity', rejected.data['errors'])
        item.refresh_from_db()
        self.assertEqual(item.quantity, 2)

        reduced = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 1}, format='json',
        )
        self.assertEqual(reduced.status_code, 200)
        self.assertEqual(reduced.data['item']['quantity'], 1)

    def test_lowered_limit_preserves_existing_quantity_and_allows_customer_to_reduce(self):
        self.add_item(quantity=5)
        item = CartItem.objects.get(cart__customer=self.customer)
        self.product.maximum_quantity_per_customer = 3
        self.product.save(update_fields=('maximum_quantity_per_customer',))

        retrieved = self.client.get(self.cart_url)
        serialized_item = retrieved.data['cart']['items'][0]
        self.assertEqual(serialized_item['quantity'], 5)
        self.assertEqual(serialized_item['product']['maximum_quantity_per_customer'], 3)
        self.assertTrue(CartItem.objects.filter(pk=item.pk, quantity=5).exists())

        increased = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 6}, format='json',
        )
        self.assertEqual(increased.status_code, 400)
        reduced = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 3}, format='json',
        )
        self.assertEqual(reduced.status_code, 200)
        self.assertEqual(reduced.data['item']['quantity'], 3)

    def test_update_quantity_is_absolute_and_recalculates_totals(self):
        self.add_item(quantity=2)
        item = CartItem.objects.get(cart__customer=self.customer)
        self.product.price = Decimal('15.25')
        self.product.save(update_fields=['price'])

        response = self.client.patch(
            f'{self.items_url}{item.id}/', {'quantity': 3}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['item']['unit_price'], '15.25')
        self.assertEqual(response.data['item']['item_subtotal'], '45.75')
        self.assertEqual(response.data['cart']['total'], '45.75')

    def test_update_rejects_quantity_over_stock(self):
        self.add_item(quantity=1)
        item = CartItem.objects.get(cart__customer=self.customer)
        response = self.client.patch(
            f'{self.items_url}{item.id}/', {'quantity': 9}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_remove_item_and_clear_cart(self):
        self.add_item(quantity=2)
        item = CartItem.objects.get(cart__customer=self.customer)
        removed = self.client.delete(f'{self.items_url}{item.id}/')
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(CartItem.objects.filter(pk=item.id).exists())

        self.add_item(quantity=1)
        cleared = self.client.delete(self.cart_url)
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.data['cart']['items'], [])

    def test_customer_cannot_access_another_customers_item(self):
        other_cart = Cart.objects.create(customer=self.other_customer)
        other_item = CartItem.objects.create(
            cart=other_cart, product=self.product, quantity=1,
        )

        response = self.client.patch(
            f'{self.items_url}{other_item.id}/', {'quantity': 2}, format='json',
        )
        self.assertEqual(response.status_code, 404)

    def test_unavailable_products_are_rejected(self):
        unavailable_cases = (
            {'is_published': False},
            {'is_deleted': True},
        )
        for index, fields in enumerate(unavailable_cases, start=1):
            with self.subTest(fields=fields):
                product = Product.objects.create(
                    name=f'Unavailable Product {index}',
                    price=Decimal('20.00'),
                    category=self.category,
                    stock_quantity=4,
                    is_published=True,
                )
                Product.objects.filter(pk=product.pk).update(**fields)
                response = self.add_item(product_id=product.pk)
                self.assertEqual(response.status_code, 400)

        inactive_category = Category.objects.create(name='Inactive Cart Category')
        inactive_product = Product.objects.create(
            name='Inactive Category Product', price=Decimal('10.00'),
            category=inactive_category, stock_quantity=2, is_published=True,
        )
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])
        response = self.add_item(product_id=inactive_product.pk)
        self.assertEqual(response.status_code, 400)

        deleted_category = Category.objects.create(name='Deleted Cart Category')
        deleted_product = Product.objects.create(
            name='Deleted Category Product', price=Decimal('10.00'),
            category=deleted_category, stock_quantity=2, is_published=True,
        )
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )
        response = self.add_item(product_id=deleted_product.pk)
        self.assertEqual(response.status_code, 400)

    def test_out_of_stock_and_invalid_quantities_are_rejected(self):
        self.product.stock_quantity = 0
        self.product.save(update_fields=['stock_quantity'])
        self.assertEqual(self.add_item().status_code, 400)

        self.product.stock_quantity = 8
        self.product.save(update_fields=['stock_quantity'])
        for quantity in (0, -1, 100, 'invalid'):
            with self.subTest(quantity=quantity):
                response = self.add_item(quantity=quantity)
                self.assertEqual(response.status_code, 400)

    def test_unexpected_client_fields_are_rejected(self):
        response = self.add_item(price='0.01', total='0.01')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(CartItem.objects.filter(cart__customer=self.customer).exists())

    def test_product_price_changes_are_reflected_in_retrieved_cart(self):
        self.add_item(quantity=2)
        self.product.price = Decimal('21.00')
        self.product.save(update_fields=['price'])

        response = self.client.get(self.cart_url)
        self.assertEqual(response.data['cart']['items'][0]['item_subtotal'], '42.00')
        self.assertEqual(response.data['cart']['total'], '42.00')


class WishlistAPITests(TestCase):
    wishlist_url = '/api/wishlist/'
    items_url = '/api/wishlist/items/'

    def setUp(self):
        self.customer = User.objects.create_user(
            username='wishlist-api-customer',
            email='wishlist-api-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='wishlist-api-other',
            email='wishlist-api-other@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='wishlist-api-admin',
            email='wishlist-api-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.category = Category.objects.create(name='Wishlist API Category')
        self.product = Product.objects.create(
            name='Wishlist API Product',
            price=Decimal('45.50'),
            category=self.category,
            stock_quantity=3,
            is_published=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    def add_item(self, payload=None):
        return self.client.post(
            self.items_url,
            payload if payload is not None else {'product_id': self.product.pk},
            format='json',
        )

    def test_anonymous_users_cannot_access_wishlist_endpoints(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        self.client.force_authenticate(user=None)

        self.assertEqual(self.client.get(self.wishlist_url).status_code, 401)
        self.assertEqual(self.add_item().status_code, 401)
        self.assertEqual(self.client.delete(f'{self.items_url}{item.pk}/').status_code, 401)

    def test_admin_users_cannot_access_customer_wishlist_endpoints(self):
        self.client.force_authenticate(self.admin)

        self.assertEqual(self.client.get(self.wishlist_url).status_code, 403)
        self.assertEqual(self.add_item().status_code, 403)

    def test_blocked_and_inactive_customers_cannot_access_wishlist(self):
        for field, value in (('is_blocked', True), ('is_active', False)):
            with self.subTest(field=field):
                user = User.objects.create_user(
                    username=f'wishlist-{field}',
                    email=f'wishlist-{field}@example.com',
                    password='CustomerPassword123!',
                    role='customer',
                    **{field: value},
                )
                self.client.force_authenticate(user)
                self.assertEqual(self.client.get(self.wishlist_url).status_code, 403)

    def test_get_creates_empty_wishlist_for_current_customer(self):
        response = self.client.get(self.wishlist_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['wishlist']['items'], [])
        self.assertEqual(Wishlist.objects.get(customer=self.customer).pk, response.data['wishlist']['id'])

    def test_get_returns_only_the_authenticated_customers_items_newest_first(self):
        customer_wishlist = Wishlist.objects.create(customer=self.customer)
        other_wishlist = Wishlist.objects.create(customer=self.other_customer)
        older = WishlistItem.objects.create(wishlist=customer_wishlist, product=self.product)
        second_product = Product.objects.create(
            name='Wishlist API Second Product',
            price=Decimal('79.00'),
            category=self.category,
            is_published=True,
        )
        newer = WishlistItem.objects.create(wishlist=customer_wishlist, product=second_product)
        WishlistItem.objects.create(wishlist=other_wishlist, product=self.product)

        response = self.client.get(self.wishlist_url)

        self.assertEqual(response.status_code, 200)
        items = response.data['wishlist']['items']
        self.assertEqual([item['id'] for item in items], [newer.pk, older.pk])
        self.assertEqual(
            [item['product_id'] for item in items],
            [second_product.pk, self.product.pk],
        )

    def test_post_adds_eligible_product_with_authoritative_customer_safe_data(self):
        response = self.add_item({'product_id': self.product.pk})

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['item']['product_id'], self.product.pk)
        self.assertEqual(response.data['item']['availability'], 'in_stock')
        self.assertEqual(response.data['item']['product']['price'], '45.50')
        self.assertNotIn('stock_quantity', response.data['item']['product'])
        self.assertNotIn('is_deleted', response.data['item']['product'])
        self.assertNotIn('price', self.client.get(self.wishlist_url).data['wishlist'])
        self.assertEqual(WishlistItem.objects.count(), 1)

    def test_post_allows_out_of_stock_product(self):
        self.product.stock_quantity = 0
        self.product.save(update_fields=['stock_quantity'])

        response = self.add_item()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['item']['availability'], 'out_of_stock')
        self.assertEqual(response.data['item']['product']['id'], self.product.pk)

    def test_wishlist_availability_uses_available_stock(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        Product._base_manager.filter(pk=self.product.pk).update(
            stock_quantity=5,
            reserved_quantity=2,
            quarantined_quantity=2,
            non_saleable_quantity=1,
        )

        response = self.client.get(self.wishlist_url)
        item = response.data['wishlist']['items'][0]
        self.assertEqual(item['availability'], 'out_of_stock')
        self.assertEqual(item['product']['availability'], 'out_of_stock')

    def test_post_rejects_unpublished_and_soft_deleted_products(self):
        unpublished = Product.objects.create(
            name='Wishlist Unpublished Product',
            price=Decimal('20.00'),
            category=self.category,
            is_published=False,
        )
        deleted = Product.objects.create(
            name='Wishlist Deleted Product',
            price=Decimal('21.00'),
            category=self.category,
            is_published=True,
        )
        Product.objects.filter(pk=deleted.pk).update(is_deleted=True)

        for product in (unpublished, deleted):
            with self.subTest(product=product.name):
                response = self.add_item({'product_id': product.pk})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(WishlistItem.objects.exists())

    def test_post_rejects_products_in_inactive_or_soft_deleted_categories(self):
        inactive_category = Category.objects.create(name='Wishlist Inactive Category')
        inactive_product = Product.objects.create(
            name='Wishlist Inactive Category Product',
            price=Decimal('15.00'),
            category=inactive_category,
            is_published=True,
        )
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])

        deleted_category = Category.objects.create(name='Wishlist Deleted Category')
        deleted_product = Product.objects.create(
            name='Wishlist Deleted Category Product',
            price=Decimal('16.00'),
            category=deleted_category,
            is_published=True,
        )
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )

        for product in (inactive_product, deleted_product):
            with self.subTest(product=product.name):
                response = self.add_item({'product_id': product.pk})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(WishlistItem.objects.exists())

    def test_post_validates_missing_malformed_and_nonexistent_product_ids(self):
        for payload in ({}, {'product_id': 'invalid'}, {'product_id': 999999}):
            with self.subTest(payload=payload):
                response = self.add_item(payload)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.data['success'])

    def test_post_rejects_client_supplied_product_information(self):
        response = self.add_item({'product_id': self.product.pk, 'price': '0.01'})

        self.assertEqual(response.status_code, 400)
        self.assertFalse(WishlistItem.objects.exists())

    def test_duplicate_post_is_idempotent(self):
        first = self.add_item()
        second = self.add_item()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.data['success'])
        self.assertIn('already', second.data['message'].lower())
        self.assertEqual(WishlistItem.objects.count(), 1)

    def test_delete_removes_an_owned_item(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        response = self.client.delete(f'{self.items_url}{item.pk}/')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertFalse(WishlistItem.objects.filter(pk=item.pk).exists())

    def test_customer_cannot_delete_another_customers_item(self):
        wishlist = Wishlist.objects.create(customer=self.other_customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        response = self.client.delete(f'{self.items_url}{item.pk}/')

        self.assertEqual(response.status_code, 404)
        self.assertTrue(WishlistItem.objects.filter(pk=item.pk).exists())

    def test_delete_returns_not_found_for_unknown_item(self):
        response = self.client.delete(f'{self.items_url}999999/')

        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.data['success'])

    def test_get_marks_unavailable_products_without_exposing_product_details(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        unpublished = Product.objects.create(
            name='Wishlist Hidden Unpublished',
            price=Decimal('30.00'),
            category=self.category,
            is_published=False,
        )
        soft_deleted = Product.objects.create(
            name='Wishlist Hidden Deleted',
            price=Decimal('31.00'),
            category=self.category,
            is_published=True,
        )
        Product.objects.filter(pk=soft_deleted.pk).update(is_deleted=True)
        inactive_category = Category.objects.create(name='Wishlist Hidden Inactive')
        inactive = Product.objects.create(
            name='Wishlist Hidden Inactive Product',
            price=Decimal('32.00'),
            category=inactive_category,
            is_published=True,
        )
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])
        deleted_category = Category.objects.create(name='Wishlist Hidden Deleted Category')
        deleted_category_product = Product.objects.create(
            name='Wishlist Hidden Deleted Category Product',
            price=Decimal('33.00'),
            category=deleted_category,
            is_published=True,
        )
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )
        items = [
            WishlistItem.objects.create(wishlist=wishlist, product=product)
            for product in (unpublished, soft_deleted, inactive, deleted_category_product)
        ]

        response = self.client.get(self.wishlist_url)

        self.assertEqual(response.status_code, 200)
        by_id = {item['id']: item for item in response.data['wishlist']['items']}
        for item in items:
            self.assertEqual(by_id[item.pk]['availability'], 'unavailable')
            self.assertIsNone(by_id[item.pk]['product'])
            self.assertEqual(by_id[item.pk]['product_id'], item.product_id)


class ProductImageModelTests(TestCase):
    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(self.media_directory.cleanup)
        self.addCleanup(media_override.disable)
        self.category = Category.objects.create(name='Bedroom')
        self.product = Product.objects.create(
            name='Bed Frame',
            price=Decimal('999.00'),
            category=self.category,
        )

    @staticmethod
    def make_image(name='product.jpg', image_format='JPEG', size=(120, 120), exif=None):
        image_data = BytesIO()
        image = Image.new('RGB', size, color=(120, 120, 120))
        save_options = {}
        if exif:
            exif_data = Image.Exif()
            for key, value in exif.items():
                exif_data[key] = value
            save_options['exif'] = exif_data
        image.save(image_data, format=image_format, **save_options)
        content_types = {
            'JPEG': 'image/jpeg',
            'PNG': 'image/png',
            'WEBP': 'image/webp',
        }
        return SimpleUploadedFile(name, image_data.getvalue(), content_type=content_types.get(image_format, 'image/png'))

    def test_product_images_are_related_ordered_and_stored_with_safe_names(self):
        later = ProductImage.objects.create(
            product=self.product,
            image=self.make_image('customer-name.jpg'),
            sort_order=4,
        )
        first = ProductImage.objects.create(
            product=self.product,
            image=self.make_image('another-name.jpg'),
            sort_order=1,
            is_primary=True,
            alt_text='Bed frame detail',
        )

        self.assertEqual(list(self.product.images.all()), [first, later])
        self.assertEqual(first.alt_text, 'Bed frame detail')
        self.assertTrue(first.image.name.startswith(f'product_images/product_{self.product.id}/'))
        self.assertNotIn('customer-name', os.path.basename(first.image.name))
        self.assertTrue(first.image.storage.exists(first.image.name))
        self.assertTrue(first.is_primary)

    def test_one_primary_image_per_product_is_enforced(self):
        primary = ProductImage.objects.create(
            product=self.product,
            image=self.make_image('primary.jpg'),
            is_primary=True,
        )
        other = ProductImage.objects.create(
            product=self.product,
            image=self.make_image('other.jpg'),
        )

        other.is_primary = True
        with self.assertRaises(ValidationError):
            other.save()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ProductImage.objects.filter(pk=other.pk).update(is_primary=True)

        primary.refresh_from_db()
        self.assertTrue(primary.is_primary)

    def test_maximum_product_image_count_is_enforced(self):
        for index in range(MAX_PRODUCT_IMAGES):
            ProductImage.objects.create(
                product=self.product,
                image=self.make_image(f'image-{index}.jpg'),
                sort_order=index,
            )

        with self.assertRaises(ValidationError):
            ProductImage.objects.create(
                product=self.product,
                image=self.make_image('ninth.jpg'),
            )

        self.assertEqual(self.product.images.count(), MAX_PRODUCT_IMAGES)

    def test_image_upload_is_reencoded_and_exif_orientation_is_applied(self):
        upload = self.make_image(
            'with-orientation.jpg',
            size=(120, 200),
            exif={274: 6},
        )
        product_image = ProductImage.objects.create(product=self.product, image=upload)

        with Image.open(product_image.image.path) as stored_image:
            self.assertEqual(stored_image.size, (200, 120))
            self.assertNotIn('exif', stored_image.info)

    def test_png_and_webp_images_are_accepted(self):
        for image_format, extension in (('PNG', 'png'), ('WEBP', 'webp')):
            with self.subTest(image_format=image_format):
                image = ProductImage.objects.create(
                    product=self.product,
                    image=self.make_image(f'catalog-image.{extension}', image_format=image_format),
                )
                self.assertTrue(image.image.name.endswith(f'.{extension}'))
                self.assertTrue(image.image.storage.exists(image.image.name))

    def test_invalid_image_content_extension_size_and_dimensions_are_rejected(self):
        invalid_content = SimpleUploadedFile('broken.jpg', b'not an image', content_type='image/jpeg')
        with self.assertRaises(ValidationError):
            ProductImage.objects.create(product=self.product, image=invalid_content)

        mismatched_extension = self.make_image('wrong.jpg', image_format='PNG')
        with self.assertRaises(ValidationError):
            ProductImage.objects.create(product=self.product, image=mismatched_extension)

        oversized = SimpleUploadedFile(
            'oversized.jpg',
            b'x' * (MAX_PRODUCT_IMAGE_SIZE + 1),
            content_type='image/jpeg',
        )
        with self.assertRaises(ValidationError):
            ProductImage.objects.create(product=self.product, image=oversized)

        too_small = self.make_image('too-small.jpg', size=(99, 120))
        with self.assertRaises(ValidationError):
            ProductImage.objects.create(product=self.product, image=too_small)

        too_large = self.make_image('too-large.png', image_format='PNG', size=(4001, 100))
        with self.assertRaises(ValidationError):
            ProductImage.objects.create(product=self.product, image=too_large)

    def test_animated_png_is_rejected(self):
        image_data = BytesIO()
        first = Image.new('RGB', (120, 120), color='black')
        second = Image.new('RGB', (120, 120), color='white')
        first.save(
            image_data,
            format='PNG',
            save_all=True,
            append_images=[second],
            duration=100,
            loop=0,
        )
        animated = SimpleUploadedFile(
            'animated.png',
            image_data.getvalue(),
            content_type='image/png',
        )

        with self.assertRaises(ValidationError):
            ProductImage.objects.create(product=self.product, image=animated)


class ProductSerializerTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Serializer Category')

    def data(self, **overrides):
        result = {
            'name': 'Oak Chair', 'price': '120.50',
            'category': self.category.pk, 'stock_quantity': 2,
        }
        result.update(overrides)
        return result

    def test_valid_data_trims_name_and_saves_with_model_slug(self):
        serializer = ProductSerializer(data=self.data(name='  Oak Chair  '))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertEqual(product.name, 'Oak Chair')
        self.assertEqual(product.slug, 'oak-chair')
        self.assertEqual(product.price, Decimal('120.50'))

    def test_missing_empty_and_whitespace_names_are_rejected(self):
        missing = self.data()
        del missing['name']
        for data in (missing, self.data(name=''), self.data(name='   ')):
            serializer = ProductSerializer(data=data)
            self.assertFalse(serializer.is_valid())
            self.assertIn('name', serializer.errors)

    def test_names_without_unicode_letters_are_rejected(self):
        for name in ('---??,,,..@!%&*', '@@@###', '123456!!!'):
            with self.subTest(name=name):
                serializer = ProductSerializer(data=self.data(name=name))
                self.assertFalse(serializer.is_valid())
                self.assertIn('name', serializer.errors)

    def test_english_numeric_punctuation_and_malayalam_names_are_accepted(self):
        names = (
            'Wooden Chair', 'Chair 2026', 'Modern Office Desk',
            'Wooden Chair - Premium', 'Wooden Chair (Brown)',
            '3-in-1 Storage Rack', 'മരം കൊണ്ടുള്ള കസേര',
        )
        for index, name in enumerate(names):
            with self.subTest(name=name):
                serializer = ProductSerializer(data=self.data(name=name))
                self.assertTrue(serializer.is_valid(), serializer.errors)
                # Each name is independent; the serializer validates without saving.
                self.assertEqual(serializer.validated_data['name'], name)

    def test_duplicate_name_is_case_insensitive_and_non_deleted_only(self):
        Product.objects.create(name='Oak Chair', price='10.00', category=self.category)
        serializer = ProductSerializer(data=self.data(name='oAK cHair'))
        self.assertFalse(serializer.is_valid())
        self.assertIn('name', serializer.errors)

    def test_duplicate_validation_still_trims_surrounding_whitespace(self):
        Product.objects.create(name='Oak Chair', price='10.00', category=self.category)
        serializer = ProductSerializer(data=self.data(name='  oAK cHair  '))
        self.assertFalse(serializer.is_valid())
        self.assertIn('name', serializer.errors)

    def test_price_and_stock_validation(self):
        self.assertTrue(ProductSerializer(data=self.data(price='0.01')).is_valid())
        for price in ('0.00', '-1.00', '1.001'):
            serializer = ProductSerializer(data=self.data(price=price))
            self.assertFalse(serializer.is_valid())
            self.assertIn('price', serializer.errors)
        self.assertTrue(ProductSerializer(data=self.data(stock_quantity=0)).is_valid())
        serializer = ProductSerializer(data=self.data(stock_quantity=-1))
        self.assertFalse(serializer.is_valid())
        self.assertIn('stock_quantity', serializer.errors)

    def test_maximum_quantity_per_customer_validation_and_default(self):
        default_serializer = ProductSerializer(data=self.data(name='Default Limit Chair'))
        self.assertTrue(default_serializer.is_valid(), default_serializer.errors)
        self.assertEqual(default_serializer.save().maximum_quantity_per_customer, 99)

        custom_serializer = ProductSerializer(data=self.data(
            name='Custom Limit Chair',
            maximum_quantity_per_customer=3,
        ))
        self.assertTrue(custom_serializer.is_valid(), custom_serializer.errors)
        self.assertEqual(custom_serializer.save().maximum_quantity_per_customer, 3)

        for index, value in enumerate((0, -1, 100, 'not-an-integer')):
            with self.subTest(value=value):
                serializer = ProductSerializer(
                    data=self.data(
                        name=f'Invalid Limit Chair {index}',
                        maximum_quantity_per_customer=value,
                    ),
                )
                self.assertFalse(serializer.is_valid())
                self.assertIn('maximum_quantity_per_customer', serializer.errors)

    def test_only_active_non_deleted_categories_can_be_assigned(self):
        inactive = Category.objects.create(name='Inactive Category', is_active=False)
        deleted = Category.objects.create(name='Deleted Category')
        deleted.delete()
        for category in (inactive, deleted):
            serializer = ProductSerializer(data=self.data(category=category.pk))
            self.assertFalse(serializer.is_valid())
            self.assertIn('category', serializer.errors)

    def test_patch_preserves_omitted_category_and_rejects_invalid_category(self):
        product = Product.objects.create(name='Existing Chair', price='10.00', category=self.category)
        serializer = ProductSerializer(product, data={'description': 'Updated'}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.save().category_id, self.category.pk)
        inactive = Category.objects.create(name='Inactive', is_active=False)
        serializer = ProductSerializer(product, data={'category': inactive.pk}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn('category', serializer.errors)

    def test_slug_deleted_state_and_internal_fields_are_protected(self):
        for field, value in (('slug', 'client-slug'), ('is_deleted', True),
                             ('created_at', '2020-01-01T00:00:00Z')):
            serializer = ProductSerializer(data=self.data(**{field: value}))
            self.assertFalse(serializer.is_valid())
            self.assertIn(field, serializer.errors)


class ProductImageSerializerTests(TestCase):
    def setUp(self):
        self.temp_media = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.temp_media.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.temp_media.cleanup)
        category = Category.objects.create(name='Image Category')
        self.product = Product.objects.create(name='Image Product', price='10.00', category=category)

    @staticmethod
    def make_image(name='image.jpg', fmt='JPEG', size=(120, 120)):
        data = BytesIO()
        Image.new('RGB', size).save(data, format=fmt)
        mime = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp', 'GIF': 'image/gif'}[fmt]
        return SimpleUploadedFile(name, data.getvalue(), content_type=mime)

    def data(self, **overrides):
        result = {'product': self.product.pk, 'image': self.make_image(),
                  'alt_text': 'Product image', 'sort_order': 2, 'is_primary': False}
        result.update(overrides)
        return result

    def test_jpeg_png_and_webp_are_accepted(self):
        for fmt, name in (('JPEG', 'x.jpg'), ('PNG', 'x.png'), ('WEBP', 'x.webp')):
            serializer = ProductImageSerializer(data=self.data(image=self.make_image(name, fmt)))
            self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_corrupt_unsupported_oversized_and_invalid_dimensions_rejected(self):
        corrupt = SimpleUploadedFile('broken.jpg', b'not-image', content_type='image/jpeg')
        unsupported = self.make_image('x.gif', 'GIF')
        oversized = SimpleUploadedFile('big.jpg', b'x' * (MAX_PRODUCT_IMAGE_SIZE + 1), content_type='image/jpeg')
        small = self.make_image('small.jpg', size=(99, 120))
        large = self.make_image('large.png', 'PNG', size=(4001, 100))
        for image in (corrupt, unsupported, oversized, small, large):
            serializer = ProductImageSerializer(data=self.data(image=image))
            self.assertFalse(serializer.is_valid(), image.name)
            self.assertIn('image', serializer.errors)

    def test_animated_image_is_rejected(self):
        data = BytesIO()
        first = Image.new('RGB', (120, 120), color='black')
        second = Image.new('RGB', (120, 120), color='white')
        first.save(data, format='PNG', save_all=True, append_images=[second], duration=100, loop=0)
        animated = SimpleUploadedFile('animated.png', data.getvalue(), content_type='image/png')
        serializer = ProductImageSerializer(data=self.data(image=animated))
        self.assertFalse(serializer.is_valid())
        self.assertIn('image', serializer.errors)

    def test_count_primary_and_metadata_validation(self):
        for index in range(MAX_PRODUCT_IMAGES):
            ProductImage.objects.create(product=self.product, image=self.make_image(f'{index}.jpg'))
        serializer = ProductImageSerializer(data=self.data())
        self.assertFalse(serializer.is_valid())
        self.assertIn('product', serializer.errors)

        ProductImage.objects.all().delete()
        ProductImage.objects.create(product=self.product, image=self.make_image('primary.jpg'), is_primary=True)
        serializer = ProductImageSerializer(data=self.data(is_primary=True))
        self.assertFalse(serializer.is_valid())
        self.assertIn('is_primary', serializer.errors)

        serializer = ProductImageSerializer(data=self.data(alt_text=' Detail ', sort_order=3))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data['alt_text'], 'Detail')
        self.assertEqual(serializer.validated_data['sort_order'], 3)


class AdminProductListAPITests(TestCase):
    url = '/api/admin/products/'

    def setUp(self):
        self.admin = User.objects.create_user(
            username='product-list-admin', email='product-list-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-list-customer', email='product-list-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.category = Category.objects.create(name='Furniture')

    def make_product(self, name='Oak Chair', **kwargs):
        fields = {
            'name': name, 'price': Decimal('100.00'), 'category': self.category,
        }
        fields.update(kwargs)
        return Product.objects.create(**fields)

    def test_admin_lists_products_and_includes_publication_states(self):
        published = self.make_product('Published Chair', is_published=True)
        unpublished = self.make_product('Draft Table', is_published=False)

        response = self.admin_client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        returned_ids = {item['id'] for item in response.data['products']}
        self.assertEqual(returned_ids, {published.id, unpublished.id})
        self.assertEqual(response.data['message'], 'Products retrieved successfully.')
        self.assertEqual(response.data['total_stock'], 0)

    def test_unauthenticated_and_customer_access_are_rejected(self):
        anonymous = APIClient().get(self.url)
        customer = self.customer_client.get(self.url)
        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(customer.status_code, 403)
        self.assertNotIn('total_stock', anonymous.data)
        self.assertNotIn('total_stock', customer.data)

    def test_total_stock_sums_non_deleted_products_across_pages_and_ignores_list_filters(self):
        products = [
            self.make_product(
                f'Stock Product {index}',
                stock_quantity=index + 1,
                is_published=index % 2 == 0,
            )
            for index in range(12)
        ]
        deleted = self.make_product('Deleted Stock Product', stock_quantity=1000)
        deleted.delete()

        response = self.admin_client.get(self.url, {
            'page': 2,
            'page_size': 3,
            'is_published': 'true',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['page'], 2)
        self.assertEqual(response.data['total_stock'], sum(
            product.stock_quantity for product in products
        ))

    def test_total_stock_updates_after_product_soft_deletion(self):
        product = self.make_product('Stock To Delete', stock_quantity=8)
        self.make_product('Stock To Keep', stock_quantity=3)

        before = self.admin_client.get(self.url)
        product.delete()
        after = self.admin_client.get(self.url)

        self.assertEqual(before.data['total_stock'], 11)
        self.assertEqual(after.data['total_stock'], 3)

    def test_total_stock_updates_after_product_stock_edit(self):
        product = self.make_product('Stock To Edit', stock_quantity=4)
        response = self.admin_client.patch(
            f'{self.url}{product.pk}/',
            {'stock_quantity': 15},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.admin_client.get(self.url).data['total_stock'], 15)

    def test_empty_catalog_total_stock_is_zero(self):
        response = self.admin_client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 0)
        self.assertEqual(response.data['total_stock'], 0)

    def test_soft_deleted_products_are_excluded(self):
        visible = self.make_product('Visible Product')
        deleted = self.make_product('Deleted Product')
        deleted.delete()

        response = self.admin_client.get(self.url)

        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['products'][0]['id'], visible.id)

    def test_products_in_inactive_categories_remain_visible(self):
        product = self.make_product('Inactive Category Product')
        self.category.is_active = False
        self.category.save(update_fields=['is_active'])

        response = self.admin_client.get(self.url)

        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['products'][0]['id'], product.id)
        self.assertFalse(response.data['products'][0]['category']['is_active'])

    def test_search_matches_name_slug_partially_and_case_insensitively(self):
        name_match = self.make_product('Modern Oak Table')
        slug_match = self.make_product('Other Item', slug='Living-Room-Set')
        self.make_product('Unrelated')

        for term, expected_id in (
            ('MODERN OAK', name_match.id),
            ('room-SE', slug_match.id),
        ):
            with self.subTest(search=term):
                response = self.admin_client.get(self.url, {'search': f'  {term}  '})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['count'], 1)
                self.assertEqual(response.data['products'][0]['id'], expected_id)

    def test_category_publication_and_stock_filters(self):
        second_category = Category.objects.create(name='Lighting')
        matching = self.make_product(
            'Available', category=second_category, is_published=True, stock_quantity=4,
        )
        self.make_product('Unavailable', is_published=False, stock_quantity=0)

        combinations = (
            ({'category': second_category.pk}, matching.id),
            ({'is_published': 'true'}, matching.id),
            ({'stock_status': 'in_stock'}, matching.id),
            ({'stock_status': 'out_of_stock'}, None),
        )
        for params, expected in combinations:
            with self.subTest(params=params):
                response = self.admin_client.get(self.url, params)
                self.assertEqual(response.status_code, 200)
                ids = [item['id'] for item in response.data['products']]
                if expected is None:
                    self.assertEqual(len(ids), 1)
                else:
                    self.assertEqual(ids, [expected])

        response = self.admin_client.get(self.url, {'is_published': 'false'})
        self.assertEqual(response.data['count'], 1)

    def test_invalid_filters_and_pagination_values_return_field_errors(self):
        for params, field in (
            ({'category': 'abc'}, 'category'),
            ({'category': '0'}, 'category'),
            ({'is_published': 'sometimes'}, 'is_published'),
            ({'stock_status': 'low_stock'}, 'stock_status'),
            ({'page': 'nope'}, 'page'),
            ({'page_size': 'nope'}, 'page_size'),
            ({'page_size': '0'}, 'page_size'),
        ):
            with self.subTest(params=params):
                response = self.admin_client.get(self.url, params)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.data['success'])
                self.assertIn(field, response.data['errors'])

    def test_pagination_defaults_custom_page_size_and_maximum(self):
        for index in range(12):
            self.make_product(f'Page Product {index}')

        default_response = self.admin_client.get(self.url)
        custom_response = self.admin_client.get(self.url, {'page': 2, 'page_size': 5})
        self.assertEqual(default_response.data['page_size'], 10)
        self.assertEqual(len(default_response.data['products']), 10)
        self.assertEqual(custom_response.data['page'], 2)
        self.assertEqual(custom_response.data['page_size'], 5)
        self.assertEqual(len(custom_response.data['products']), 5)

        for index in range(89):
            self.make_product(f'Max Product {index}')
        maximum_response = self.admin_client.get(self.url, {'page_size': 1000})
        self.assertEqual(maximum_response.status_code, 200)
        self.assertEqual(maximum_response.data['page_size'], 100)
        self.assertEqual(len(maximum_response.data['products']), 100)

    def test_newest_first_ordering_uses_id_as_tie_breaker(self):
        first = self.make_product('First')
        second = self.make_product('Second')
        tie = timezone.now()
        Product.objects.filter(pk__in=[first.pk, second.pk]).update(created_at=tie)

        response = self.admin_client.get(self.url)

        self.assertEqual(
            [item['id'] for item in response.data['products']],
            sorted([first.pk, second.pk], reverse=True),
        )

    def test_product_images_are_returned_in_model_order(self):
        self.temp_media = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.temp_media.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.temp_media.cleanup)
        product = self.make_product('Product with Images')
        low = ProductImage.objects.create(
            product=product, image=ProductImageSerializerTests.make_image('low.jpg'),
            sort_order=1,
        )
        high = ProductImage.objects.create(
            product=product, image=ProductImageSerializerTests.make_image('high.jpg'),
            sort_order=5, is_primary=True,
        )

        response = self.admin_client.get(self.url)

        self.assertEqual(response.status_code, 200)
        item = response.data['products'][0]
        self.assertEqual([image['id'] for image in item['images']], [low.id, high.id])
        self.assertEqual([image['sort_order'] for image in item['images']], [1, 5])
        self.assertEqual(item['category']['id'], self.category.id)


class CustomerProductListingAPITests(TestCase):
    url = '/api/products/'

    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_directory.cleanup)
        storage_settings = override_settings(
            STORAGES=LOCAL_TEST_STORAGES,
            MEDIA_ROOT=self.media_directory.name,
        )
        storage_settings.enable()
        self.addCleanup(storage_settings.disable)
        self.client = APIClient()
        self.category = Category.objects.create(name='Living Room')

    def make_product(self, name, **kwargs):
        fields = {
            'price': Decimal('100.00'),
            'category': self.category,
            'is_published': True,
            'stock_quantity': 5,
        }
        fields.update(kwargs)
        return Product.objects.create(name=name, **fields)

    @staticmethod
    def make_image_file(filename):
        image_data = BytesIO()
        Image.new('RGB', (120, 120), color='gray').save(image_data, format='JPEG')
        return SimpleUploadedFile(filename, image_data.getvalue(), content_type='image/jpeg')

    @staticmethod
    def product_ids(response):
        return [product['id'] for product in response.data['products']]

    def test_public_listing_excludes_unpublished_deleted_unavailable_and_out_of_stock(self):
        visible = self.make_product('Visible Chair')
        self.make_product('Draft Chair', is_published=False)
        self.make_product('Sold Out Chair', stock_quantity=0)
        deleted = self.make_product('Deleted Chair')
        Product.objects.filter(pk=deleted.pk).update(is_deleted=True)

        inactive_category = Category.objects.create(name='Inactive Category')
        inactive_product = self.make_product('Inactive Category Chair', category=inactive_category)
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])

        deleted_category = Category.objects.create(name='Deleted Category')
        deleted_category_product = self.make_product('Deleted Category Chair', category=deleted_category)
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(self.product_ids(response), [visible.pk])
        self.assertEqual(response.data['products'][0]['availability'], 'in_stock')
        self.assertNotIn('is_deleted', response.data['products'][0])
        self.assertNotIn('is_published', response.data['products'][0])
        self.assertEqual(response.data['products'][0]['stock_quantity'], visible.stock_quantity)
        self.assertNotIn(inactive_product.pk, self.product_ids(response))
        self.assertNotIn(deleted_category_product.pk, self.product_ids(response))

        customer = User.objects.create_user(
            username='public-list-customer',
            email='public-list-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.client.force_authenticate(customer)
        authenticated_response = self.client.get(self.url)
        self.assertEqual(authenticated_response.status_code, 200)
        self.assertEqual(self.product_ids(authenticated_response), [visible.pk])

    def test_listing_exposes_only_authoritative_stock_quantity_for_visible_products(self):
        products = {
            quantity: self.make_product(f'Visible Stock {quantity}', stock_quantity=quantity)
            for quantity in (1, 2, 3, 4)
        }
        sold_out = self.make_product('Sold Out Stock', stock_quantity=0)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        serialized = {item['id']: item for item in response.data['products']}
        for quantity, product in products.items():
            self.assertEqual(serialized[product.id]['stock_quantity'], quantity)
            self.assertNotIn('is_deleted', serialized[product.id])
            self.assertNotIn('is_published', serialized[product.id])
        self.assertNotIn(sold_out.id, serialized)

    def test_listing_uses_available_stock_after_reservations_and_restrictions(self):
        reserved = self.make_product('Fully Reserved Stock', stock_quantity=5)
        quarantined = self.make_product('Fully Quarantined Stock', stock_quantity=5)
        non_saleable = self.make_product('Fully Non Saleable Stock', stock_quantity=5)
        partial = self.make_product('Partly Available Stock', stock_quantity=10)
        Product._base_manager.filter(pk=reserved.pk).update(reserved_quantity=5)
        Product._base_manager.filter(pk=quarantined.pk).update(quarantined_quantity=5)
        Product._base_manager.filter(pk=non_saleable.pk).update(non_saleable_quantity=5)
        Product._base_manager.filter(pk=partial.pk).update(
            reserved_quantity=2,
            quarantined_quantity=2,
            non_saleable_quantity=1,
        )

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        serialized = {item['id']: item for item in response.data['products']}
        for unavailable in (reserved, quarantined, non_saleable):
            self.assertNotIn(unavailable.pk, serialized)
        self.assertEqual(serialized[partial.pk]['stock_quantity'], 5)
        self.assertEqual(serialized[partial.pk]['availability'], 'in_stock')

    def test_search_matches_name_description_and_slug_case_insensitively(self):
        name_match = self.make_product('Mahogany Chair')
        description_match = self.make_product(
            'Oak Seat',
            description='A comfortable LOUNGE chair for reading.',
        )
        slug_match = self.make_product('Occasional Seat', slug='reading-chair-set')
        self.make_product('Unrelated Table')

        response = self.client.get(self.url, {'search': '  CHAIR  '})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(self.product_ids(response)),
            {name_match.pk, description_match.pk, slug_match.pk},
        )

        empty_search = self.client.get(self.url, {'search': '   '})
        self.assertEqual(empty_search.status_code, 200)
        self.assertEqual(empty_search.data['count'], 4)

        no_results = self.client.get(self.url, {'search': 'does-not-exist'})
        self.assertEqual(no_results.status_code, 200)
        self.assertEqual(no_results.data['count'], 0)
        self.assertEqual(no_results.data['products'], [])

    def test_each_supported_sort_uses_stable_allowed_ordering(self):
        alpha = self.make_product('Alpha', price=Decimal('300.00'))
        bravo = self.make_product('bravo', price=Decimal('100.00'))
        charlie = self.make_product('Charlie', price=Decimal('200.00'))
        cases = (
            ('price_asc', [bravo.pk, charlie.pk, alpha.pk]),
            ('price_desc', [alpha.pk, charlie.pk, bravo.pk]),
            ('name_asc', [alpha.pk, bravo.pk, charlie.pk]),
            ('name_desc', [charlie.pk, bravo.pk, alpha.pk]),
        )
        for sort, expected in cases:
            with self.subTest(sort=sort):
                response = self.client.get(self.url, {'sort': sort})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.product_ids(response), expected)

        legacy_sort = self.client.get(self.url, {'sort': 'price_low_to_high'})
        self.assertEqual(self.product_ids(legacy_sort), [bravo.pk, charlie.pk, alpha.pk])
        invalid_sort = self.client.get(self.url, {'sort': 'created_at'})
        self.assertEqual(invalid_sort.status_code, 400)
        self.assertIn('sort', invalid_sort.data['errors'])

    def test_category_and_price_filters_can_be_combined(self):
        match = self.make_product('Mid-price Chair', price=Decimal('500.00'))
        cheap = self.make_product('Too Cheap Chair', price=Decimal('99.00'))
        expensive = self.make_product('Too Expensive Chair', price=Decimal('1000.00'))
        other_category = Category.objects.create(name='Bedroom')
        other_category_product = self.make_product(
            'Other Category Chair',
            category=other_category,
            price=Decimal('500.00'),
        )

        response = self.client.get(self.url, {
            'category': self.category.pk,
            'min_price': '100.00',
            'max_price': '800.00',
            'search': 'chair',
            'sort': 'price_asc',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.product_ids(response), [match.pk])

        minimum_only = self.client.get(self.url, {'min_price': '500.00'})
        self.assertEqual(
            set(self.product_ids(minimum_only)),
            {match.pk, expensive.pk, other_category_product.pk},
        )
        maximum_only = self.client.get(self.url, {'max_price': '100.00'})
        self.assertEqual(self.product_ids(maximum_only), [cheap.pk])

    def test_invalid_category_and_price_filters_return_field_errors(self):
        inactive_category = Category.objects.create(name='Unavailable Category', is_active=False)
        deleted_category = Category.objects.create(name='Deleted Filter Category')
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )
        cases = (
            ({'category': 'invalid'}, 'category'),
            ({'category': '0'}, 'category'),
            ({'category': '999999'}, 'category'),
            ({'category': str(inactive_category.pk)}, 'category'),
            ({'category': str(deleted_category.pk)}, 'category'),
            ({'min_price': '-1.00'}, 'min_price'),
            ({'max_price': 'not-a-price'}, 'max_price'),
            ({'min_price': '10.001'}, 'min_price'),
            ({'min_price': '900.00', 'max_price': '100.00'}, 'min_price'),
        )
        for params, field in cases:
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data['errors'])

    def test_pagination_defaults_page_size_cap_and_invalid_page(self):
        for index in range(12):
            self.make_product(f'Page Product {index:03d}')

        default_response = self.client.get(self.url)
        self.assertEqual(default_response.data['page_size'], 10)
        self.assertEqual(default_response.data['total_pages'], 2)
        self.assertEqual(len(default_response.data['products']), 10)

        page_response = self.client.get(self.url, {'page': 2, 'page_size': 3})
        self.assertEqual(page_response.data['page'], 2)
        self.assertEqual(page_response.data['page_size'], 3)
        self.assertEqual(len(page_response.data['products']), 3)

        capped_response = self.client.get(self.url, {'page_size': 1000})
        self.assertEqual(capped_response.data['page_size'], 100)

        invalid_page = self.client.get(self.url, {'page': 'invalid'})
        self.assertEqual(invalid_page.status_code, 400)
        self.assertIn('page', invalid_page.data['errors'])

    def test_response_serializes_ordered_customer_safe_image_metadata(self):
        product = self.make_product('Image Chair')
        later = ProductImage.objects.create(
            product=product,
            image=self.make_image_file('later.jpg'),
            alt_text='Side view',
            sort_order=2,
        )
        primary = ProductImage.objects.create(
            product=product,
            image=self.make_image_file('primary.jpg'),
            alt_text='Front view',
            sort_order=0,
            is_primary=True,
        )

        response = self.client.get(self.url)
        item = response.data['products'][0]
        self.assertEqual([image['id'] for image in item['images']], [primary.pk, later.pk])
        self.assertEqual(item['images'][0]['alt_text'], 'Front view')
        self.assertIn('/media/', item['images'][0]['image'])
        self.assertEqual(item['stock_quantity'], product.stock_quantity)
        self.assertNotIn('is_deleted', item)


class CustomerProductDetailAPITests(TestCase):
    url_prefix = '/api/products/'

    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_directory.cleanup)
        storage_settings = override_settings(
            STORAGES=LOCAL_TEST_STORAGES,
            MEDIA_ROOT=self.media_directory.name,
        )
        storage_settings.enable()
        self.addCleanup(storage_settings.disable)
        self.client = APIClient()
        self.category = Category.objects.create(name='Living Room Detail')

    def make_product(self, name, **kwargs):
        fields = {
            'price': Decimal('250.00'),
            'category': self.category,
            'is_published': True,
            'stock_quantity': 5,
        }
        fields.update(kwargs)
        return Product.objects.create(name=name, **fields)

    @staticmethod
    def make_image_file(filename):
        image_data = BytesIO()
        Image.new('RGB', (120, 120), color='gray').save(image_data, format='JPEG')
        return SimpleUploadedFile(filename, image_data.getvalue(), content_type='image/jpeg')

    def detail_url(self, slug):
        return f'{self.url_prefix}{slug}/'

    def test_anonymous_and_customer_can_retrieve_customer_safe_product_details(self):
        product = self.make_product('Walnut Lounge Chair')
        response = self.client.get(self.detail_url(product.slug))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        details = response.data['product']
        self.assertEqual(details['id'], product.id)
        self.assertEqual(details['name'], product.name)
        self.assertEqual(details['slug'], product.slug)
        self.assertEqual(details['category'], {
            'id': self.category.id,
            'name': self.category.name,
            'slug': self.category.slug,
        })
        self.assertEqual(details['availability'], 'in_stock')
        self.assertEqual(details['stock_quantity'], product.stock_quantity)
        self.assertNotIn('is_deleted', details)
        self.assertNotIn('is_published', details)
        self.assertIn('related_products', response.data)

        customer = User.objects.create_user(
            username='product-detail-customer',
            email='product-detail-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.client.force_authenticate(user=customer)
        customer_response = self.client.get(self.detail_url(product.slug))
        self.assertEqual(customer_response.status_code, 200)

    def test_details_include_out_of_stock_availability_and_ordered_image_gallery(self):
        product = self.make_product('Out of Stock Chair', stock_quantity=0)
        later = ProductImage.objects.create(
            product=product,
            image=self.make_image_file('detail-later.jpg'),
            alt_text='Side view',
            sort_order=4,
        )
        primary = ProductImage.objects.create(
            product=product,
            image=self.make_image_file('detail-primary.jpg'),
            alt_text='Front view',
            sort_order=0,
            is_primary=True,
        )

        response = self.client.get(self.detail_url(product.slug))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['product']['availability'], 'out_of_stock')
        images = response.data['product']['images']
        self.assertEqual([image['id'] for image in images], [primary.id, later.id])
        self.assertEqual(images[0]['alt_text'], 'Front view')
        self.assertIn('/media/', images[0]['image'])
        self.assertEqual(images[0]['is_primary'], True)
        self.assertEqual(response.data['product']['stock_quantity'], 0)

    def test_details_return_authoritative_stock_for_zero_through_normal_stock(self):
        for quantity in (0, 1, 2, 3, 4):
            with self.subTest(stock_quantity=quantity):
                product = self.make_product(f'Detail Stock {quantity}', stock_quantity=quantity)
                response = self.client.get(self.detail_url(product.slug))

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['product']['stock_quantity'], quantity)
                expected_availability = 'in_stock' if quantity else 'out_of_stock'
                self.assertEqual(response.data['product']['availability'], expected_availability)

    def test_details_report_available_stock_and_availability_consistently(self):
        cases = (
            ('Reserved Detail Stock', 5, {'reserved_quantity': 5}, 0, 'out_of_stock'),
            ('Quarantined Detail Stock', 5, {'quarantined_quantity': 5}, 0, 'out_of_stock'),
            ('Non Saleable Detail Stock', 5, {'non_saleable_quantity': 5}, 0, 'out_of_stock'),
            (
                'Partly Available Detail Stock',
                10,
                {
                    'reserved_quantity': 2,
                    'quarantined_quantity': 1,
                    'non_saleable_quantity': 1,
                },
                6,
                'in_stock',
            ),
        )
        for name, physical_stock, buckets, available, availability in cases:
            with self.subTest(name=name):
                product = self.make_product(name, stock_quantity=physical_stock)
                Product._base_manager.filter(pk=product.pk).update(**buckets)
                response = self.client.get(self.detail_url(product.slug))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['product']['stock_quantity'], available)
                self.assertEqual(response.data['product']['availability'], availability)

    def test_related_products_are_limited_ordered_and_customer_visible(self):
        current = self.make_product('Current Table')
        candidates = [self.make_product(f'Related Chair {index}') for index in range(5)]
        restricted = self.make_product('Reserved Suggestion', stock_quantity=5)
        Product._base_manager.filter(pk=restricted.pk).update(reserved_quantity=5)
        self.make_product('Unpublished Suggestion', is_published=False)
        self.make_product('Out of Stock Suggestion', stock_quantity=0)
        deleted = self.make_product('Deleted Suggestion')
        Product.objects.filter(pk=deleted.pk).update(is_deleted=True)
        other_category = Category.objects.create(name='Bedroom Detail')
        self.make_product('Other Category Suggestion', category=other_category)

        response = self.client.get(self.detail_url(current.slug))

        self.assertEqual(response.status_code, 200)
        related = response.data['related_products']
        expected_ids = [product.id for product in reversed(candidates[-4:])]
        self.assertEqual([product['id'] for product in related], expected_ids)
        self.assertLessEqual(len(related), 4)
        self.assertNotIn(current.id, [product['id'] for product in related])
        for product in related:
            self.assertNotIn('is_deleted', product)
            self.assertNotIn('stock_quantity', product)
            self.assertNotIn('is_published', product)

    def test_unavailable_product_or_category_and_unknown_slug_return_404(self):
        soft_deleted = self.make_product('Soft Deleted Detail')
        Product.objects.filter(pk=soft_deleted.pk).update(is_deleted=True)
        unpublished = self.make_product('Unpublished Detail', is_published=False)
        inactive_category = Category.objects.create(name='Inactive Detail')
        inactive = self.make_product('Inactive Category Detail', category=inactive_category)
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])
        deleted_category = Category.objects.create(name='Deleted Detail Category')
        deleted_category_product = self.make_product('Deleted Category Detail', category=deleted_category)
        Category._base_manager.filter(pk=deleted_category.pk).update(is_deleted=True, is_active=False)

        for slug in (
            soft_deleted.slug,
            unpublished.slug,
            inactive.slug,
            deleted_category_product.slug,
            'no-such-product',
        ):
            with self.subTest(slug=slug):
                response = self.client.get(self.detail_url(slug))
                self.assertEqual(response.status_code, 404)
                self.assertFalse(response.data['success'])

    def test_customer_listing_and_admin_product_detail_routes_remain_unchanged(self):
        product = self.make_product('Existing API Chair')
        listing = self.client.get('/api/products/')
        self.assertEqual(listing.status_code, 200)
        self.assertIn(product.id, [item['id'] for item in listing.data['products']])

        admin = User.objects.create_user(
            username='product-detail-admin',
            email='product-detail-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.client.force_authenticate(user=admin)
        admin_detail = self.client.get(f'/api/admin/products/{product.id}/')
        self.assertEqual(admin_detail.status_code, 200)
        self.assertEqual(admin_detail.data['product']['id'], product.id)


class CustomerCategoryListingAPITests(TestCase):
    url = '/api/products/categories/'

    def setUp(self):
        self.client = APIClient()

    def make_visible_product(self, category, name):
        return Product.objects.create(
            name=name,
            price=Decimal('120.00'),
            category=category,
            stock_quantity=1,
            is_published=True,
        )

    def test_anonymous_request_returns_customer_visible_active_categories(self):
        zulu = Category.objects.create(name='Zulu')
        alpha = Category.objects.create(name='Alpha')
        inactive = Category.objects.create(name='Inactive')
        deleted = Category.objects.create(name='Deleted')
        no_available_products = Category.objects.create(name='Coming Soon')
        restricted_only = Category.objects.create(name='Restricted Inventory')

        self.make_visible_product(zulu, 'Zulu Chair')
        self.make_visible_product(alpha, 'Alpha Table')
        self.make_visible_product(inactive, 'Inactive Chair')
        deleted_product = self.make_visible_product(deleted, 'Deleted Chair')
        inactive.is_active = False
        inactive.save(update_fields=['is_active'])
        deleted_product.delete()
        deleted.delete()
        Product.objects.create(
            name='Unpublished Chair', price=Decimal('90.00'),
            category=no_available_products, stock_quantity=4, is_published=False,
        )
        Product.objects.create(
            name='Out of Stock Chair', price=Decimal('80.00'),
            category=no_available_products, stock_quantity=0, is_published=True,
        )
        restricted_product = Product.objects.create(
            name='Reserved Chair', price=Decimal('110.00'),
            category=restricted_only, stock_quantity=3, is_published=True,
        )
        Product._base_manager.filter(pk=restricted_product.pk).update(reserved_quantity=3)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(
            response.data['categories'],
            [
                {'id': alpha.id, 'name': 'Alpha', 'slug': 'alpha'},
                {'id': zulu.id, 'name': 'Zulu', 'slug': 'zulu'},
            ],
        )
        for category_data in response.data['categories']:
            self.assertEqual(set(category_data), {'id', 'name', 'slug'})

    def test_authenticated_customer_can_access_public_categories(self):
        customer = User.objects.create_user(
            username='public-category-customer',
            email='public-category-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        category = Category.objects.create(name='Dining')
        self.make_visible_product(category, 'Dining Table')
        self.client.force_authenticate(user=customer)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['categories'][0]['id'], category.id)

    def test_admin_category_api_remains_available_with_its_existing_contract(self):
        admin = User.objects.create_user(
            username='public-category-admin',
            email='public-category-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.client.force_authenticate(user=admin)

        response = self.client.get('/api/admin/categories/')

        self.assertEqual(response.status_code, 200)
        self.assertIn('count', response.data)
        self.assertIn('categories', response.data)


class AdminProductDetailUpdateAPITests(TestCase):
    list_url = '/api/admin/products/'

    def setUp(self):
        self.admin = User.objects.create_user(
            username='product-detail-admin', email='product-detail-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-detail-customer', email='product-detail-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.category = Category.objects.create(name='Detail Category')
        self.product = Product.objects.create(
            name='Walnut Table', price=Decimal('250.00'), category=self.category,
            description='Original description', stock_quantity=7, is_published=True,
        )

    def detail_url(self, product_id=None):
        return f'{self.list_url}{product_id or self.product.pk}/'

    def test_admin_can_retrieve_product_with_category_and_ordered_images(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        later = ProductImage.objects.create(
            product=self.product,
            image=ProductImageSerializerTests.make_image('later.jpg'),
            sort_order=4,
        )
        first = ProductImage.objects.create(
            product=self.product,
            image=ProductImageSerializerTests.make_image('first.jpg'),
            sort_order=1,
            is_primary=True,
        )

        response = self.admin_client.get(self.detail_url())

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['product']['category']['id'], self.category.id)
        self.assertEqual(response.data['product']['maximum_quantity_per_customer'], 99)
        self.assertEqual(
            [image['id'] for image in response.data['product']['images']],
            [first.id, later.id],
        )

    def test_detail_permissions_and_missing_or_soft_deleted_products(self):
        self.assertEqual(APIClient().get(self.detail_url()).status_code, 401)
        self.assertEqual(self.customer_client.get(self.detail_url()).status_code, 403)
        self.assertEqual(self.admin_client.get(self.detail_url(999999)).status_code, 404)

        self.product.delete()
        self.assertEqual(self.admin_client.get(self.detail_url()).status_code, 404)
        self.assertEqual(
            self.admin_client.patch(self.detail_url(), {'description': 'No'}, format='json').status_code,
            404,
        )

    def test_patch_updates_all_supported_fields_and_regenerates_slug(self):
        new_category = Category.objects.create(name='Updated Category')
        response = self.admin_client.patch(
            self.detail_url(),
            {
                'name': 'Modern Walnut Table',
                'description': 'New description',
                'price': '400.50',
                'category': new_category.pk,
                'stock_quantity': 12,
                'maximum_quantity_per_customer': 4,
                'is_published': False,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['product']['name'], 'Modern Walnut Table')
        self.assertEqual(response.data['product']['slug'], 'modern-walnut-table')
        self.assertEqual(response.data['product']['description'], 'New description')
        self.assertEqual(response.data['product']['price'], '400.50')
        self.assertEqual(response.data['product']['category']['id'], new_category.id)
        self.assertEqual(response.data['product']['stock_quantity'], 12)
        self.assertEqual(response.data['product']['maximum_quantity_per_customer'], 4)
        self.assertFalse(response.data['product']['is_published'])

    def test_partial_description_update_preserves_omitted_fields_and_slug(self):
        old_slug = self.product.slug
        response = self.admin_client.patch(
            self.detail_url(), {'description': 'Only description changed'}, format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['product']['slug'], old_slug)
        self.assertEqual(response.data['product']['price'], '250.00')
        self.assertEqual(response.data['product']['category']['id'], self.category.id)
        self.assertEqual(response.data['product']['stock_quantity'], 7)
        self.assertTrue(response.data['product']['is_published'])

    def test_partial_update_does_not_require_reuploading_existing_images(self):
        with tempfile.TemporaryDirectory() as media_root, override_settings(
            MEDIA_ROOT=media_root,
            STORAGES=LOCAL_TEST_STORAGES,
        ):
            existing_image = ProductImage.objects.create(
                product=self.product,
                image=ProductImageSerializerTests.make_image('existing.jpg'),
                is_primary=True,
            )
            stored_name = existing_image.image.name

            response = self.admin_client.patch(
                self.detail_url(), {'description': 'Updated without image upload'}, format='json',
            )

            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data['product']['description'], 'Updated without image upload')
            self.assertEqual(
                [image['id'] for image in response.data['product']['images']],
                [existing_image.pk],
            )
            self.assertTrue(existing_image.image.storage.exists(stored_name))

    def test_patch_uses_unicode_name_validation_and_accepts_malayalam(self):
        for name in ('മരം കൊണ്ടുള്ള കസേര', 'Wooden Chair - Premium', 'Chair 2026'):
            response = self.admin_client.patch(
                self.detail_url(), {'name': name}, format='json',
            )
            self.assertEqual(response.status_code, 200, response.data)

    def test_patch_rejects_punctuation_only_and_number_only_names(self):
        for name in ('---??,,,..@!%&*', '@@@###', '123456!!!'):
            response = self.admin_client.patch(
                self.detail_url(), {'name': name}, format='json',
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn('name', response.data['errors'])

    def test_patch_rejects_duplicate_names_case_insensitively(self):
        Product.objects.create(
            name='Another Product', price=Decimal('15.00'), category=self.category,
        )
        response = self.admin_client.patch(
            self.detail_url(), {'name': '  aNOTHer pRODUCT '}, format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.data['errors'])

    def test_patch_rejects_invalid_price_stock_and_category(self):
        deleted_category = Category.objects.create(name='Deleted Target Category')
        deleted_category.delete()
        inactive_category = Category.objects.create(name='Inactive Target Category', is_active=False)
        invalid_updates = (
            ({'price': '0'}, 'price'),
            ({'price': '-2.00'}, 'price'),
            ({'stock_quantity': -1}, 'stock_quantity'),
            ({'maximum_quantity_per_customer': 0}, 'maximum_quantity_per_customer'),
            ({'maximum_quantity_per_customer': 100}, 'maximum_quantity_per_customer'),
            ({'maximum_quantity_per_customer': 'not-an-integer'}, 'maximum_quantity_per_customer'),
            ({'category': inactive_category.pk}, 'category'),
            ({'category': deleted_category.pk}, 'category'),
        )
        for data, field in invalid_updates:
            with self.subTest(data=data):
                response = self.admin_client.patch(self.detail_url(), data, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data['errors'])

    def test_patch_rejects_protected_fields_and_wrong_roles(self):
        for field, value in (
            ('id', 500), ('slug', 'client-slug'), ('is_deleted', True),
            ('created_at', '2020-01-01T00:00:00Z'),
            ('updated_at', '2020-01-01T00:00:00Z'),
        ):
            response = self.admin_client.patch(
                self.detail_url(), {field: value}, format='json',
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn(field, response.data['errors'])

        self.assertEqual(APIClient().patch(self.detail_url(), {'description': 'x'}, format='json').status_code, 401)
        self.assertEqual(self.customer_client.patch(self.detail_url(), {'description': 'x'}, format='json').status_code, 403)


class AdminProductImageDeleteAPITests(TestCase):
    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.admin = User.objects.create_user(
            username='product-image-delete-admin', email='product-image-delete-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-image-delete-customer', email='product-image-delete-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        category = Category.objects.create(name='Image Delete Category')
        self.product = Product.objects.create(
            name='Image Delete Product', price=Decimal('30.00'), category=category,
        )
        self.other_product = Product.objects.create(
            name='Other Image Delete Product', price=Decimal('35.00'), category=category,
        )
        self.primary = self.make_image('primary-delete.jpg', 0, True)
        self.secondary = self.make_image('secondary-delete.jpg', 1)
        self.third = self.make_image('third-delete.jpg', 2)

    def make_image(self, filename, sort_order, is_primary=False, product=None):
        return ProductImage.objects.create(
            product=product or self.product,
            image=ProductImageSerializerTests.make_image(filename),
            alt_text=filename,
            sort_order=sort_order,
            is_primary=is_primary,
        )

    def url(self, product_id=None, image_id=None):
        return (
            f'/api/admin/products/{product_id or self.product.pk}/images/'
            f'{image_id or self.secondary.pk}/'
        )

    def delete_committed(self, url):
        with self.captureOnCommitCallbacks(execute=True):
            return self.admin_client.delete(url)

    def test_non_primary_delete_preserves_primary_and_removes_record_and_file(self):
        stored_name = self.secondary.image.name
        storage = self.secondary.image.storage

        response = self.delete_committed(self.url(image_id=self.secondary.pk))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertTrue(response.data['image']['deleted'])
        self.assertFalse(ProductImage.objects.filter(pk=self.secondary.pk).exists())
        self.primary.refresh_from_db()
        self.assertTrue(self.primary.is_primary)
        self.assertFalse(storage.exists(stored_name))

    def test_primary_delete_promotes_lowest_order_remaining_image(self):
        response = self.delete_committed(self.url(image_id=self.primary.pk))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(ProductImage.objects.filter(pk=self.primary.pk).exists())
        self.secondary.refresh_from_db()
        self.third.refresh_from_db()
        self.assertTrue(self.secondary.is_primary)
        self.assertFalse(self.third.is_primary)
        self.assertEqual(
            ProductImage.objects.filter(product=self.product, is_primary=True).count(),
            1,
        )
        self.assertEqual(response.data['image']['promoted_primary_image_id'], self.secondary.pk)

    def test_deleting_only_image_is_rejected_until_replacement_is_uploaded(self):
        self.secondary.delete()
        self.third.delete()
        stored_name = self.primary.image.name
        storage = self.primary.image.storage

        response = self.delete_committed(self.url(image_id=self.primary.pk))

        self.assertEqual(response.status_code, 400)
        self.assertIn('image', response.data['errors'])
        self.assertTrue(ProductImage.objects.filter(pk=self.primary.pk).exists())
        self.assertTrue(storage.exists(stored_name))

    def test_product_with_no_images_returns_404_for_image_id(self):
        self.primary.delete()
        self.secondary.delete()
        self.third.delete()
        response = self.admin_client.delete(self.url(image_id=999999))
        self.assertEqual(response.status_code, 404)

    def test_shared_file_is_not_deleted_while_another_image_references_it(self):
        shared_name = self.secondary.image.name
        shared_storage = self.secondary.image.storage
        shared_reference = ProductImage.objects.create(
            product=self.other_product,
            image=shared_name,
            alt_text='Shared storage reference',
            sort_order=0,
        )

        response = self.delete_committed(self.url(image_id=self.secondary.pk))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(ProductImage.objects.filter(pk=shared_reference.pk).exists())
        self.assertTrue(shared_storage.exists(shared_name))

    def test_rollback_restores_record_and_does_not_remove_file(self):
        stored_name = self.primary.image.name
        storage = self.primary.image.storage
        callbacks = []
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with transaction.atomic():
                response = self.admin_client.delete(self.url(image_id=self.primary.pk))
                self.assertEqual(response.status_code, 200)
                transaction.set_rollback(True)

        self.primary.refresh_from_db()
        self.assertTrue(ProductImage.objects.filter(pk=self.primary.pk).exists())
        self.assertTrue(self.primary.is_primary)
        self.assertTrue(storage.exists(stored_name))
        self.assertEqual(callbacks, [])

    def test_missing_and_unrelated_objects_return_404(self):
        self.assertEqual(self.admin_client.delete(self.url(product_id=999999)).status_code, 404)
        self.assertEqual(self.admin_client.delete(self.url(image_id=999999)).status_code, 404)
        self.assertEqual(
            self.admin_client.delete(
                self.url(product_id=self.other_product.pk, image_id=self.secondary.pk),
            ).status_code,
            404,
        )
        self.product.delete()
        self.assertEqual(self.admin_client.delete(self.url()).status_code, 404)

    def test_permissions_require_admin(self):
        self.assertEqual(APIClient().delete(self.url()).status_code, 401)
        self.assertEqual(self.customer_client.delete(self.url()).status_code, 403)


class AdminProductImageDeleteConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.admin = User.objects.create_user(
            username='product-image-delete-concurrent-admin',
            email='product-image-delete-concurrent-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        category = Category.objects.create(name='Concurrent Image Delete Category')
        self.product = Product.objects.create(
            name='Concurrent Image Delete Product', price=Decimal('30.00'), category=category,
        )
        self.primary = self.create_image('concurrent-primary.jpg', 0, True)
        self.secondary = self.create_image('concurrent-secondary.jpg', 1)

    def create_image(self, filename, sort_order, is_primary=False):
        return ProductImage.objects.create(
            product=self.product,
            image=ProductImageSerializerTests.make_image(filename),
            sort_order=sort_order,
            is_primary=is_primary,
        )

    def run_request(self, barrier, path, method):
        close_old_connections()
        try:
            client = APIClient()
            client.force_authenticate(self.admin)
            barrier.wait(timeout=15)
            if method == 'delete':
                return client.delete(path)
            return client.patch(path, {'is_primary': True}, format='json')
        finally:
            connections.close_all()

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_primary_delete_and_change_keep_single_primary(self):
        barrier = Barrier(2)
        delete_path = f'/api/admin/products/{self.product.pk}/images/{self.primary.pk}/'
        patch_path = f'/api/admin/products/{self.product.pk}/images/{self.secondary.pk}/'
        with ThreadPoolExecutor(max_workers=2) as executor:
            delete_future = executor.submit(self.run_request, barrier, delete_path, 'delete')
            patch_future = executor.submit(self.run_request, barrier, patch_path, 'patch')
            responses = [delete_future.result(timeout=60), patch_future.result(timeout=60)]

        self.assertEqual([response.status_code for response in responses], [200, 200])
        self.assertFalse(ProductImage.objects.filter(pk=self.primary.pk).exists())
        self.assertEqual(
            ProductImage.objects.filter(product=self.product, is_primary=True).count(),
            1,
        )
        self.secondary.refresh_from_db()
        self.assertTrue(self.secondary.is_primary)


class AdminProductImageUpdateAPITests(TestCase):
    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.admin = User.objects.create_user(
            username='product-image-update-admin', email='product-image-update-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-image-update-customer', email='product-image-update-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        category = Category.objects.create(name='Image Update Category')
        self.product = Product.objects.create(
            name='Image Update Product', price=Decimal('30.00'), category=category,
        )
        self.other_product = Product.objects.create(
            name='Other Image Update Product', price=Decimal('35.00'), category=category,
        )
        self.primary = self.make_image('primary.jpg', 0, is_primary=True)
        self.secondary = self.make_image('secondary.jpg', 1)
        self.third = self.make_image('third.jpg', 2)

    def make_image(self, filename, sort_order, is_primary=False, product=None):
        return ProductImage.objects.create(
            product=product or self.product,
            image=ProductImageSerializerTests.make_image(filename),
            alt_text=filename,
            sort_order=sort_order,
            is_primary=is_primary,
        )

    def url(self, product_id=None, image_id=None):
        return (
            f'/api/admin/products/{product_id or self.product.pk}/images/'
            f'{image_id or self.secondary.pk}/'
        )

    def test_alt_text_sort_order_and_multiple_field_updates_preserve_omitted_fields(self):
        original_file = self.secondary.image.name
        original_url = self.admin_client.get(
            f'/api/admin/products/{self.product.pk}/images/'
        ).data['images'][1]['image']
        response = self.admin_client.patch(
            self.url(),
            {'alt_text': 'Updated alt', 'sort_order': 9},
            format='json',
        )
        self.secondary.refresh_from_db()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.secondary.alt_text, 'Updated alt')
        self.assertEqual(self.secondary.sort_order, 9)
        self.assertFalse(self.secondary.is_primary)
        self.assertEqual(self.secondary.image.name, original_file)
        self.assertEqual(response.data['image']['image'], original_url)
        self.assertTrue(self.secondary.image.storage.exists(original_file))

        partial = self.admin_client.patch(
            self.url(), {'alt_text': 'Alt only'}, format='json',
        )
        self.assertEqual(partial.status_code, 200)
        self.assertEqual(partial.data['image']['sort_order'], 9)
        self.assertFalse(partial.data['image']['is_primary'])

    def test_primary_change_clears_old_primary_and_leaves_exactly_one(self):
        response = self.admin_client.patch(
            self.url(image_id=self.secondary.pk), {'is_primary': True}, format='json',
        )
        self.primary.refresh_from_db()
        self.secondary.refresh_from_db()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(self.secondary.is_primary)
        self.assertFalse(self.primary.is_primary)
        self.assertEqual(
            ProductImage.objects.filter(product=self.product, is_primary=True).count(),
            1,
        )

    def test_unsetting_primary_promotes_lowest_order_remaining_image(self):
        response = self.admin_client.patch(
            self.url(image_id=self.primary.pk), {'is_primary': False}, format='json',
        )
        self.primary.refresh_from_db()
        self.secondary.refresh_from_db()
        self.third.refresh_from_db()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(self.primary.is_primary)
        self.assertTrue(self.secondary.is_primary)
        self.assertFalse(self.third.is_primary)
        self.assertEqual(
            ProductImage.objects.filter(product=self.product, is_primary=True).count(),
            1,
        )

    def test_only_primary_image_may_be_unset_when_no_alternative_exists(self):
        self.secondary.delete()
        self.third.delete()

        response = self.admin_client.patch(
            self.url(image_id=self.primary.pk), {'is_primary': False}, format='json',
        )
        self.primary.refresh_from_db()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(self.primary.is_primary)
        self.assertEqual(ProductImage.objects.filter(product=self.product, is_primary=True).count(), 0)

    def test_unknown_and_protected_fields_are_rejected(self):
        for field, value in (
            ('image', 'replacement.jpg'), ('product', self.other_product.pk),
            ('id', 999), ('created_at', '2020-01-01T00:00:00Z'),
            ('unexpected', 'value'),
        ):
            response = self.admin_client.patch(
                self.url(), {field: value}, format='json',
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn(field, response.data['errors'])

    def test_unrelated_or_missing_objects_return_404(self):
        self.assertEqual(self.admin_client.patch(self.url(image_id=999999), {'alt_text': 'x'}).status_code, 404)
        self.assertEqual(
            self.admin_client.patch(
                self.url(product_id=self.other_product.pk, image_id=self.secondary.pk),
                {'alt_text': 'x'}, format='json',
            ).status_code,
            404,
        )
        self.product.delete()
        self.assertEqual(
            self.admin_client.patch(self.url(), {'alt_text': 'x'}, format='json').status_code,
            404,
        )
        self.assertEqual(
            self.admin_client.patch(self.url(product_id=999999), {'alt_text': 'x'}, format='json').status_code,
            404,
        )

    def test_permissions_require_admin(self):
        self.assertEqual(APIClient().patch(self.url(), {'alt_text': 'x'}, format='json').status_code, 401)
        self.assertEqual(self.customer_client.patch(self.url(), {'alt_text': 'x'}, format='json').status_code, 403)

    def test_primary_change_rolls_back_when_save_fails(self):
        with patch.object(
            ProductImageMetadataUpdateSerializer,
            'update',
            side_effect=IntegrityError('simulated update failure'),
        ):
            response = self.admin_client.patch(
                self.url(image_id=self.secondary.pk), {'is_primary': True}, format='json',
            )

        self.primary.refresh_from_db()
        self.secondary.refresh_from_db()
        self.assertEqual(response.status_code, 400)
        self.assertTrue(self.primary.is_primary)
        self.assertFalse(self.secondary.is_primary)
        self.assertEqual(
            ProductImage.objects.filter(product=self.product, is_primary=True).count(),
            1,
        )


class AdminProductImageUploadAPITests(TestCase):
    url_template = '/api/admin/products/{product_id}/images/'

    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.admin = User.objects.create_user(
            username='product-image-upload-admin', email='product-image-upload-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-image-upload-customer', email='product-image-upload-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        category = Category.objects.create(name='Upload Category')
        self.product = Product.objects.create(
            name='Upload Product', price=Decimal('40.00'), category=category,
        )

    def url(self, product_id=None):
        return self.url_template.format(product_id=product_id or self.product.pk)

    @staticmethod
    def make_upload(name, image_format='JPEG', size=(120, 120), corrupt=False):
        if corrupt:
            return SimpleUploadedFile(name, b'not-an-image', content_type='image/jpeg')
        data = BytesIO()
        Image.new('RGB', size, color='gray').save(data, format=image_format)
        content_type = {
            'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp',
            'GIF': 'image/gif',
        }[image_format]
        return SimpleUploadedFile(name, data.getvalue(), content_type=content_type)

    def post_files(self, files, metadata=None, product_id=None, client=None):
        data = {'images': files}
        if metadata is not None:
            data['metadata'] = json.dumps(metadata)
        return (client or self.admin_client).post(
            self.url(product_id), data, format='multipart',
        )

    def stored_file_count(self):
        return sum(len(files) for _, _, files in os.walk(self.media_directory.name))

    def test_admin_uploads_multiple_images_with_aligned_metadata_and_response_urls(self):
        response = self.post_files(
            [self.make_upload('front.jpg'), self.make_upload('side.png', 'PNG')],
            [
                {'alt_text': 'Front view', 'sort_order': 2, 'is_primary': False},
                {'alt_text': 'Side view', 'sort_order': 1, 'is_primary': True},
            ],
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(response.data['success'])
        images = response.data['images']
        self.assertEqual([image['sort_order'] for image in images], [1, 2])
        self.assertEqual([image['alt_text'] for image in images], ['Side view', 'Front view'])
        self.assertTrue(images[0]['is_primary'])
        self.assertTrue(all(image['image'].startswith('http://testserver/media/') for image in images))
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 2)

    def test_single_image_upload_and_empty_image_request(self):
        empty_response = self.post_files([])
        self.assertEqual(empty_response.status_code, 400)
        self.assertIn('images', empty_response.data['errors'])

        response = self.post_files([self.make_upload('single.webp', 'WEBP')])
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(response.data['images']), 1)
        self.assertFalse(response.data['images'][0]['is_primary'])

    def test_replacement_upload_succeeds_before_old_image_is_removed(self):
        existing = ProductImage.objects.create(
            product=self.product,
            image=self.make_upload('original.jpg'),
            is_primary=True,
        )
        old_name = existing.image.name
        old_storage = existing.image.storage

        uploaded = self.post_files(
            [self.make_upload('replacement.png', 'PNG')],
            [{'alt_text': 'Replacement', 'sort_order': 0}],
        )

        self.assertEqual(uploaded.status_code, 201, uploaded.data)
        replacement_id = uploaded.data['images'][0]['id']
        self.assertTrue(old_storage.exists(old_name))
        self.assertTrue(ProductImage.objects.filter(pk=existing.pk).exists())

        with self.captureOnCommitCallbacks(execute=True):
            deleted = self.admin_client.delete(
                f'/api/admin/products/{self.product.pk}/images/{existing.pk}/',
            )

        self.assertEqual(deleted.status_code, 200, deleted.data)
        replacement = ProductImage.objects.get(pk=replacement_id)
        self.assertTrue(replacement.is_primary)
        self.assertFalse(ProductImage.objects.filter(pk=existing.pk).exists())
        self.assertFalse(old_storage.exists(old_name))

    def test_permissions_and_missing_or_soft_deleted_product(self):
        self.assertEqual(
            self.post_files([self.make_upload('auth.jpg')], client=APIClient()).status_code,
            401,
        )
        self.assertEqual(
            self.post_files([self.make_upload('customer.jpg')], client=self.customer_client).status_code,
            403,
        )
        self.assertEqual(
            self.post_files([self.make_upload('missing.jpg')], product_id=999999).status_code,
            404,
        )
        self.product.delete()
        self.assertEqual(self.post_files([self.make_upload('deleted.jpg')]).status_code, 404)

    def test_validation_rejects_unsupported_corrupt_oversized_and_invalid_dimensions(self):
        oversized = SimpleUploadedFile(
            'oversized.jpg', b'x' * (MAX_PRODUCT_IMAGE_SIZE + 1), content_type='image/jpeg',
        )
        invalid_files = (
            self.make_upload('unsupported.gif', 'GIF'),
            self.make_upload('corrupt.jpg', corrupt=True),
            oversized,
            self.make_upload('small.jpg', size=(99, 120)),
            self.make_upload('large.png', 'PNG', size=(4001, 100)),
        )
        for invalid in invalid_files:
            with self.subTest(filename=invalid.name):
                before_count = self.stored_file_count()
                response = self.post_files([
                    self.make_upload('valid-first.jpg'), invalid,
                ])
                self.assertEqual(response.status_code, 400)
                self.assertIn('images', response.data['errors'])
                self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 0)
                self.assertEqual(self.stored_file_count(), before_count)

    def test_animated_image_and_invalid_metadata_are_rejected_without_saving(self):
        animated_data = BytesIO()
        Image.new('RGB', (120, 120), color='black').save(
            animated_data,
            format='PNG',
            save_all=True,
            append_images=[Image.new('RGB', (120, 120), color='white')],
            duration=100,
            loop=0,
        )
        animated = SimpleUploadedFile(
            'animated.png', animated_data.getvalue(), content_type='image/png',
        )
        response = self.post_files([self.make_upload('valid.jpg'), animated])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 0)
        self.assertEqual(self.stored_file_count(), 0)

        for metadata in (
            [{'alt_text': 'valid'}, {'sort_order': -1}],
            [{'unknown': 'not ignored'}],
            [{}, {}],
        ):
            with self.subTest(metadata=metadata):
                response = self.post_files([self.make_upload('metadata.jpg')], metadata)
                self.assertEqual(response.status_code, 400)
                self.assertIn('metadata', response.data['errors'])
                self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 0)

    def test_limit_primary_integrity_and_existing_images_on_failure(self):
        existing = ProductImage.objects.create(
            product=self.product,
            image=self.make_upload('existing.jpg'),
            is_primary=True,
        )
        old_name = existing.image.name
        for index in range(6):
            ProductImage.objects.create(
                product=self.product,
                image=self.make_upload(f'existing-{index}.jpg'),
                sort_order=index + 1,
            )
        over_limit = self.post_files(
            [self.make_upload('new-a.jpg'), self.make_upload('new-b.jpg')],
        )
        duplicate_primary = self.post_files(
            [self.make_upload('primary.jpg')], [{'is_primary': True}],
        )

        self.assertEqual(over_limit.status_code, 400)
        self.assertEqual(duplicate_primary.status_code, 400)
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 7)
        self.assertTrue(existing.image.storage.exists(old_name))
        self.assertEqual(self.stored_file_count(), 7)

    def test_persistence_failure_rolls_back_records_and_cleans_new_file(self):
        upload = self.make_upload('db-failure.jpg')
        with patch.object(ProductImage, 'save_base', side_effect=IntegrityError('simulated failure')):
            response = self.post_files([upload])

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 0)
        self.assertEqual(self.stored_file_count(), 0)

    def test_existing_images_and_list_endpoint_remain_available_after_failed_batch(self):
        existing = ProductImage.objects.create(
            product=self.product,
            image=self.make_upload('retained.jpg'),
            is_primary=True,
        )
        old_name = existing.image.name
        response = self.post_files([
            self.make_upload('valid-new.jpg'),
            self.make_upload('invalid.gif', 'GIF'),
        ])
        image_list = self.admin_client.get(self.url())

        self.assertEqual(response.status_code, 400)
        self.assertEqual(image_list.status_code, 200)
        self.assertEqual([row['id'] for row in image_list.data['images']], [existing.id])
        self.assertTrue(existing.image.storage.exists(old_name))


class AdminProductImageUploadConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.admin = User.objects.create_user(
            username='product-image-concurrent-admin',
            email='product-image-concurrent-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        category = Category.objects.create(name='Concurrent Upload Category')
        self.product = Product.objects.create(
            name='Concurrent Upload Product', price=Decimal('25.00'), category=category,
        )

    @staticmethod
    def make_upload(name):
        data = BytesIO()
        Image.new('RGB', (120, 120), color='blue').save(data, format='JPEG')
        return SimpleUploadedFile(name, data.getvalue(), content_type='image/jpeg')

    def upload_five_images(self, barrier, suffix):
        close_old_connections()
        try:
            client = APIClient()
            client.force_authenticate(self.admin)
            files = [self.make_upload(f'{suffix}-{index}.jpg') for index in range(5)]
            metadata = json.dumps([
                {'sort_order': index, 'is_primary': index == 0}
                for index in range(5)
            ])
            barrier.wait(timeout=15)
            return client.post(
                f'/api/admin/products/{self.product.pk}/images/',
                {'images': files, 'metadata': metadata},
                format='multipart',
            )
        finally:
            connections.close_all()

    # SQLite cannot model the row locks this race-condition test is asserting.
    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_batches_cannot_exceed_image_limit_or_duplicate_primary(self):
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(self.upload_five_images, barrier, f'batch-{index}')
                for index in range(2)
            ]
            responses = [future.result(timeout=60) for future in futures]

        self.assertEqual(sorted(response.status_code for response in responses), [201, 400])
        self.assertLessEqual(ProductImage.objects.filter(product=self.product).count(), MAX_PRODUCT_IMAGES)
        self.assertEqual(ProductImage.objects.filter(product=self.product, is_primary=True).count(), 1)


class AdminProductImageListAPITests(TestCase):
    list_url = '/api/admin/products/'

    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.admin = User.objects.create_user(
            username='product-image-list-admin', email='product-image-list-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-image-list-customer', email='product-image-list-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        category = Category.objects.create(name='Image List Category')
        self.product = Product.objects.create(
            name='Image List Product', price=Decimal('20.00'), category=category,
        )

    def image_url(self, product_id=None):
        product_id = product_id or self.product.pk
        return f'{self.list_url}{product_id}/images/'

    def create_image(self, product, name, sort_order):
        return ProductImage.objects.create(
            product=product,
            image=ProductImageSerializerTests.make_image(name),
            alt_text=f'Alt {sort_order}',
            sort_order=sort_order,
            is_primary=(sort_order == 1),
        )

    def test_admin_lists_images_in_order_with_safe_url_and_metadata(self):
        second = self.create_image(self.product, 'second.jpg', 5)
        first = self.create_image(self.product, 'first.jpg', 1)

        response = self.admin_client.get(self.image_url())

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(
            [image['id'] for image in response.data['images']],
            [first.id, second.id],
        )
        first_data = response.data['images'][0]
        self.assertTrue(first_data['image'].startswith('http://testserver/'))
        self.assertEqual(first_data['alt_text'], 'Alt 1')
        self.assertEqual(first_data['sort_order'], 1)
        self.assertTrue(first_data['is_primary'])
        self.assertIn('created_at', first_data)
        self.assertIn('updated_at', first_data)
        self.assertNotIn(self.media_directory.name, first_data['image'])

    def test_empty_image_collection_returns_empty_list(self):
        response = self.admin_client.get(self.image_url())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['images'], [])

    def test_images_from_other_products_are_not_exposed(self):
        other_product = Product.objects.create(
            name='Other Image Product', price=Decimal('30.00'),
            category=self.product.category,
        )
        expected = self.create_image(self.product, 'expected.jpg', 1)
        self.create_image(other_product, 'other.jpg', 1)

        response = self.admin_client.get(self.image_url())

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.data['images']], [expected.id])

    def test_missing_or_soft_deleted_product_returns_404(self):
        self.assertEqual(self.admin_client.get(self.image_url(999999)).status_code, 404)
        self.product.delete()
        self.assertEqual(self.admin_client.get(self.image_url()).status_code, 404)

    def test_permissions_require_admin(self):
        self.assertEqual(APIClient().get(self.image_url()).status_code, 401)
        self.assertEqual(self.customer_client.get(self.image_url()).status_code, 403)


class AdminProductSoftDeleteAPITests(TestCase):
    list_url = '/api/admin/products/'

    def setUp(self):
        self.admin = User.objects.create_user(
            username='product-delete-admin', email='product-delete-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-delete-customer', email='product-delete-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.category = Category.objects.create(name='Soft Delete Category')
        self.product = Product.objects.create(
            name='Soft Delete Product', price=Decimal('100.00'),
            category=self.category, is_published=True,
        )

    def detail_url(self, product_id=None):
        return f'{self.list_url}{product_id or self.product.pk}/'

    def test_permissions_require_admin(self):
        self.assertEqual(APIClient().delete(self.detail_url()).status_code, 401)
        self.assertEqual(self.customer_client.delete(self.detail_url()).status_code, 403)

    def test_delete_soft_deletes_and_preserves_record_slug_and_images(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        product_image = ProductImage.objects.create(
            product=self.product,
            image=ProductImageSerializerTests.make_image('preserved-image.jpg'),
            is_primary=True,
        )
        image_path = product_image.image.name
        image_storage = product_image.image.storage
        original_slug = self.product.slug

        response = self.admin_client.delete(self.detail_url())
        self.product.refresh_from_db()
        product_image.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['message'], 'Product deleted successfully.')
        self.assertTrue(self.product.is_deleted)
        self.assertFalse(self.product.is_published)
        self.assertEqual(self.product.slug, original_slug)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())
        self.assertTrue(ProductImage.objects.filter(pk=product_image.pk, product=self.product).exists())
        self.assertTrue(image_storage.exists(image_path))
        self.assertEqual(response.data['product']['slug'], original_slug)
        self.assertTrue(response.data['product']['is_deleted'])

    def test_nonexistent_and_already_deleted_products_return_404(self):
        self.assertEqual(self.admin_client.delete(self.detail_url(999999)).status_code, 404)
        self.assertEqual(self.admin_client.delete(self.detail_url()).status_code, 200)
        self.product.refresh_from_db()
        deleted_at = self.product.updated_at
        repeated_response = self.admin_client.delete(self.detail_url())
        self.product.refresh_from_db()

        self.assertEqual(repeated_response.status_code, 404)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())
        self.assertEqual(self.product.updated_at, deleted_at)

    def test_soft_deleted_product_is_hidden_from_list_and_detail_and_patch(self):
        response = self.admin_client.delete(self.detail_url())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.admin_client.get(self.list_url).data['count'], 0)
        self.assertEqual(self.admin_client.get(self.detail_url()).status_code, 404)
        self.assertEqual(
            self.admin_client.patch(
                self.detail_url(), {'description': 'Changed'}, format='json',
            ).status_code,
            404,
        )

    def test_deleted_product_does_not_block_category_soft_deletion(self):
        self.assertEqual(self.admin_client.delete(self.detail_url()).status_code, 200)

        self.category.delete()
        self.category.refresh_from_db()

        self.assertTrue(self.category.is_deleted)
        self.assertFalse(self.category.is_active)
        self.assertTrue(Product.objects.filter(pk=self.product.pk, is_deleted=True).exists())


class AdminProductCreateAPITests(TestCase):
    url = '/api/admin/products/'

    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=LOCAL_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.admin = User.objects.create_user(
            username='product-create-admin', email='product-create-admin@example.com',
            password='AdminPassword123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='product-create-customer', email='product-create-customer@example.com',
            password='CustomerPassword123!', role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.category = Category.objects.create(name='Product Create Category')

    def data(self, **overrides):
        data = {
            'name': 'Solid Oak Table',
            'price': '499.99',
            'category': self.category.pk,
            'stock_quantity': 5,
            'description': 'Solid oak dining table.',
        }
        data.update(overrides)
        return data

    def post_product(self, data=None, files=None, metadata=None, client=None):
        if files is None:
            files = [ProductImageModelTests.make_image('create-product.jpg')]
        payload = {**(data or self.data()), 'images': files}
        if metadata is not None:
            payload['metadata'] = json.dumps(metadata)
        return (client or self.admin_client).post(self.url, payload, format='multipart')

    def test_permissions_require_an_active_admin(self):
        self.assertEqual(APIClient().post(self.url, self.data(), format='json').status_code, 401)
        self.assertEqual(self.customer_client.post(self.url, self.data(), format='json').status_code, 403)

    def test_admin_creates_product_and_response_matches_list_structure(self):
        response = self.post_product()

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['success'])
        product = Product.objects.get(name='Solid Oak Table')
        self.assertEqual(product.slug, 'solid-oak-table')
        self.assertFalse(product.is_published)
        self.assertEqual(response.data['product']['id'], product.id)
        self.assertEqual(response.data['product']['category']['id'], self.category.id)
        self.assertEqual(len(response.data['product']['images']), 1)
        self.assertEqual(response.data['product']['stock_quantity'], 5)
        self.assertEqual(response.data['product']['maximum_quantity_per_customer'], 99)

    def test_product_creation_requires_at_least_one_image(self):
        response = self.post_product(files=[])

        self.assertEqual(response.status_code, 400)
        self.assertIn('images', response.data['errors'])
        self.assertFalse(Product.objects.exists())

    def test_admin_creates_product_with_multiple_valid_images(self):
        response = self.post_product(
            files=[
                ProductImageModelTests.make_image('first.jpg'),
                ProductImageModelTests.make_image('second.png', image_format='PNG'),
            ],
            metadata=[
                {'alt_text': 'First view', 'sort_order': 1, 'is_primary': False},
                {'alt_text': 'Second view', 'sort_order': 0, 'is_primary': True},
            ],
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(response.data['product']['images']), 2)
        self.assertEqual(
            [image['alt_text'] for image in response.data['product']['images']],
            ['Second view', 'First view'],
        )
        self.assertEqual(ProductImage.objects.count(), 2)

    def test_invalid_image_does_not_create_product_record(self):
        gif_data = BytesIO()
        Image.new('RGB', (120, 120), color='gray').save(gif_data, format='GIF')
        invalid_image = SimpleUploadedFile(
            'invalid.gif', gif_data.getvalue(), content_type='image/gif',
        )

        response = self.post_product(files=[
            ProductImageModelTests.make_image('valid-first.jpg'),
            invalid_image,
        ])

        self.assertEqual(response.status_code, 400)
        self.assertIn('images', response.data['errors'])
        self.assertFalse(Product.objects.exists())
        self.assertEqual(sum(len(files) for _, _, files in os.walk(self.media_directory.name)), 0)

    def test_image_persistence_failure_rolls_back_product_and_stored_files(self):
        with patch.object(ProductImage, 'save_base', side_effect=IntegrityError('simulated failure')):
            response = self.post_product()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductImage.objects.exists())
        self.assertEqual(sum(len(files) for _, _, files in os.walk(self.media_directory.name)), 0)

    def test_admin_can_create_product_with_custom_maximum_quantity(self):
        response = self.admin_client.post(
            self.url,
            {
                **self.data(maximum_quantity_per_customer=3),
                'images': [ProductImageModelTests.make_image('limited.jpg')],
            },
            format='multipart',
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['product']['maximum_quantity_per_customer'], 3)
        self.assertEqual(
            Product.objects.get(pk=response.data['product']['id']).maximum_quantity_per_customer,
            3,
        )

    def test_publication_flag_and_model_stock_default_are_preserved(self):
        published = self.admin_client.post(
            self.url,
            {
                **self.data(name='Published Table', is_published=True),
                'images': [ProductImageModelTests.make_image('published.jpg')],
            },
            format='multipart',
        )
        default_stock_data = self.data(name='Default Stock Table')
        del default_stock_data['stock_quantity']
        default_stock_data['images'] = [ProductImageModelTests.make_image('default-stock.jpg')]
        default_stock = self.admin_client.post(self.url, default_stock_data, format='multipart')

        self.assertEqual(published.status_code, 201)
        self.assertTrue(published.data['product']['is_published'])
        self.assertEqual(default_stock.status_code, 201)
        self.assertEqual(default_stock.data['product']['stock_quantity'], 0)

    def test_created_product_appears_in_admin_list_and_category_is_protected(self):
        created = self.post_product()
        listed = self.admin_client.get(self.url)

        self.assertEqual(created.status_code, 201)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.data['products'][0]['id'], created.data['product']['id'])
        self.assertEqual(listed.data['products'][0]['maximum_quantity_per_customer'], 99)
        with self.assertRaises(ValidationError):
            self.category.delete()

    def test_required_and_invalid_product_fields_return_field_errors(self):
        cases = (
            ({'name'}, 'name'),
            ({'price'}, 'price'),
            ({'category'}, 'category'),
        )
        for (removed,), field in cases:
            data = self.data()
            del data[removed]
            with self.subTest(missing=field):
                response = self.post_product(data)
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data['errors'])

        for name in ('', '   '):
            response = self.post_product(self.data(name=name))
            self.assertEqual(response.status_code, 400)
            self.assertIn('name', response.data['errors'])

        response = self.admin_client.post(
            self.url,
            {**self.data(name='---??,,,..@!%&*'), 'images': [ProductImageModelTests.make_image('invalid-name.jpg')]},
            format='multipart',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.data['errors'])

        for price in ('0.00', '-1.00', '1.001'):
            response = self.post_product(self.data(price=price))
            self.assertEqual(response.status_code, 400)
            self.assertIn('price', response.data['errors'])

        response = self.post_product(self.data(stock_quantity=-1))
        self.assertEqual(response.status_code, 400)
        self.assertIn('stock_quantity', response.data['errors'])

        for value in (0, -1, 100, 'not-an-integer'):
            with self.subTest(maximum_quantity_per_customer=value):
                response = self.post_product(self.data(maximum_quantity_per_customer=value))
                self.assertEqual(response.status_code, 400)
                self.assertIn('maximum_quantity_per_customer', response.data['errors'])

    def test_invalid_categories_and_duplicate_names_are_rejected(self):
        inactive = Category.objects.create(name='Inactive Product Category', is_active=False)
        deleted = Category.objects.create(name='Deleted Product Category')
        deleted.delete()
        for category_id in (inactive.pk, deleted.pk, 999999):
            response = self.post_product(self.data(category=category_id))
            self.assertEqual(response.status_code, 400)
            self.assertIn('category', response.data['errors'])

        self.post_product(self.data())
        duplicate = self.post_product(self.data(name='  sOLID oAK tABLE  '))
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn('name', duplicate.data['errors'])

    def test_protected_fields_cannot_be_controlled_by_client(self):
        for field, value in (('slug', 'client-slug'), ('is_deleted', True)):
            response = self.post_product(self.data(**{field: value}))
            self.assertEqual(response.status_code, 400)
            self.assertIn(field, response.data['errors'])
        self.assertFalse(Product.objects.exists())


class AdminCategoryAPITests(TestCase):
    list_url = '/api/admin/categories/'

    def setUp(self):
        self.admin = User.objects.create_user(
            username='category-api-admin',
            email='category-api-admin@example.com',
            password='AdminPassword123!',
            role='admin',
            is_active=True,
        )
        self.customer = User.objects.create_user(
            username='category-api-customer',
            email='category-api-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
            is_active=True,
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(user=self.customer)

    def test_unauthenticated_requests_are_denied_for_collection_and_detail(self):
        category = Category.objects.create(name='Living Room')
        client = APIClient()
        detail_url = f'{self.list_url}{category.id}/'

        responses = [
            client.get(self.list_url),
            client.post(self.list_url, {'name': 'Bedroom'}, format='json'),
            client.get(detail_url),
            client.patch(detail_url, {'name': 'Bedroom'}, format='json'),
            client.delete(detail_url),
        ]

        self.assertEqual([response.status_code for response in responses], [401] * 5)

    def test_customer_cannot_access_admin_category_apis(self):
        category = Category.objects.create(name='Living Room')

        list_response = self.customer_client.get(self.list_url)
        create_response = self.customer_client.post(
            self.list_url,
            {'name': 'Bedroom'},
            format='json',
        )
        detail_response = self.customer_client.get(f'{self.list_url}{category.id}/')

        self.assertEqual(list_response.status_code, 403)
        self.assertEqual(create_response.status_code, 403)
        self.assertEqual(detail_response.status_code, 403)

    def test_blocked_admin_cannot_access_admin_category_apis(self):
        self.admin.is_blocked = True
        self.admin.save(update_fields=['is_blocked'])

        response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 403)

    def test_active_admin_can_create_category(self):
        response = self.admin_client.post(
            self.list_url,
            {'name': '  Living Room  ', 'description': 'Living room furniture.'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['category']['name'], 'Living Room')
        self.assertEqual(response.data['category']['slug'], 'living-room')
        self.assertFalse(response.data['category']['is_deleted'])

    def test_list_includes_inactive_but_excludes_soft_deleted_categories(self):
        active = Category.objects.create(name='Active Category')
        inactive = Category.objects.create(name='Inactive Category', is_active=False)
        deleted = Category.objects.create(name='Deleted Category')
        deleted.delete()

        response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['count'], 2)
        returned_ids = [item['id'] for item in response.data['categories']]
        self.assertIn(active.id, returned_ids)
        self.assertIn(inactive.id, returned_ids)
        self.assertNotIn(deleted.id, returned_ids)

    def test_search_matches_exact_case_insensitive_and_partial_names(self):
        category = Category.objects.create(name='Living Room Furniture')

        for term in ('Living Room Furniture', 'living room furniture', 'ving Room'):
            with self.subTest(search=term):
                response = self.admin_client.get(self.list_url, {'search': term})

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['count'], 1)
                self.assertEqual(response.data['categories'][0]['id'], category.id)

    def test_search_with_no_matches_returns_empty_result(self):
        Category.objects.create(name='Dining Room')

        response = self.admin_client.get(self.list_url, {'search': 'outdoor'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 0)
        self.assertEqual(response.data['categories'], [])

    def test_empty_search_returns_all_non_deleted_including_inactive(self):
        active = Category.objects.create(name='Active Living')
        inactive = Category.objects.create(name='Inactive Living', is_active=False)
        deleted = Category.objects.create(name='Deleted Living')
        deleted.delete()

        for term in ('', '   '):
            with self.subTest(search=term):
                response = self.admin_client.get(self.list_url, {'search': term})

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['count'], 2)
                result_ids = {item['id'] for item in response.data['categories']}
                self.assertEqual(result_ids, {active.id, inactive.id})
                self.assertNotIn(deleted.id, result_ids)

    def test_search_never_includes_soft_deleted_categories(self):
        visible = Category.objects.create(name='Living Room')
        deleted = Category.objects.create(name='Living Room Archive')
        deleted.delete()

        response = self.admin_client.get(self.list_url, {'search': 'living'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['categories'][0]['id'], visible.id)

    def test_search_preserves_pagination_and_newest_first_ordering(self):
        categories = [
            Category.objects.create(name=f'Living Room {index}')
            for index in range(3)
        ]
        Category.objects.create(name='Bedroom')
        expected_ids = sorted((item.id for item in categories), reverse=True)

        first_page = self.admin_client.get(
            self.list_url,
            {'search': 'living', 'page': 1, 'page_size': 2},
        )
        second_page = self.admin_client.get(
            self.list_url,
            {'search': 'living', 'page': 2, 'page_size': 2},
        )

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.data['count'], 3)
        self.assertEqual(first_page.data['page'], 1)
        self.assertEqual(first_page.data['page_size'], 2)
        self.assertEqual(
            [item['id'] for item in first_page.data['categories']],
            expected_ids[:2],
        )
        self.assertEqual(second_page.data['count'], 3)
        self.assertEqual(second_page.data['page'], 2)
        self.assertEqual(
            [item['id'] for item in second_page.data['categories']],
            expected_ids[2:],
        )

    def test_list_paginates_and_orders_by_created_at_then_id(self):
        categories = [
            Category.objects.create(name=f'Category {index}')
            for index in range(12)
        ]
        tie_timestamp = timezone.now()
        Category.objects.filter(id__in=[item.id for item in categories]).update(
            created_at=tie_timestamp,
        )
        expected_ids = sorted((item.id for item in categories), reverse=True)

        first_page = self.admin_client.get(self.list_url, {'page_size': 5})
        second_page = self.admin_client.get(
            self.list_url,
            {'page': 2, 'page_size': 5},
        )
        last_page = self.admin_client.get(
            self.list_url,
            {'page': 3, 'page_size': 5},
        )

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.data['count'], 12)
        self.assertEqual(first_page.data['page'], 1)
        self.assertEqual(first_page.data['page_size'], 5)
        self.assertEqual(first_page.data['total_pages'], 3)
        self.assertIsNone(first_page.data['previous'])
        self.assertIsNotNone(first_page.data['next'])
        self.assertEqual(
            [item['id'] for item in first_page.data['categories']],
            expected_ids[:5],
        )
        self.assertEqual(
            [item['id'] for item in second_page.data['categories']],
            expected_ids[5:10],
        )
        self.assertEqual(len(last_page.data['categories']), 2)
        self.assertIsNotNone(last_page.data['previous'])
        self.assertIsNone(last_page.data['next'])

    def test_page_size_is_capped_at_one_hundred(self):
        for index in range(101):
            Category.objects.create(name=f'Page cap category {index}')

        response = self.admin_client.get(self.list_url, {'page_size': 1000})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 101)
        self.assertEqual(response.data['page_size'], 100)
        self.assertEqual(len(response.data['categories']), 100)

    def test_detail_retrieves_category_and_patch_allows_current_name(self):
        category = Category.objects.create(name='Living Room')
        detail_url = f'{self.list_url}{category.id}/'

        detail_response = self.admin_client.get(detail_url)
        update_response = self.admin_client.patch(
            detail_url,
            {'name': ' living room ', 'description': 'Updated description.'},
            format='json',
        )

        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.data['category']['id'], category.id)
        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(update_response.data['category']['name'], 'living room')
        self.assertEqual(
            update_response.data['category']['description'],
            'Updated description.',
        )

    def test_patch_name_change_regenerates_category_slug(self):
        category = Category.objects.create(name='Living Room')

        response = self.admin_client.patch(
            f'{self.list_url}{category.id}/',
            {'name': 'Modern Living Room'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['category']['name'], 'Modern Living Room')
        self.assertEqual(response.data['category']['slug'], 'modern-living-room')

    def test_admin_can_activate_and_deactivate_category_without_changing_product_data(self):
        category = Category.objects.create(name='Status Category')
        product = Product.objects.create(
            name='Status Category Product',
            price=Decimal('125.00'),
            category=category,
            stock_quantity=7,
            is_published=True,
        )
        detail_url = f'{self.list_url}{category.pk}/'

        deactivated = self.admin_client.patch(
            detail_url,
            {'is_active': False},
            format='json',
        )
        product.refresh_from_db()
        category.refresh_from_db()
        self.assertEqual(deactivated.status_code, 200)
        self.assertFalse(deactivated.data['category']['is_active'])
        self.assertFalse(category.is_deleted)
        self.assertTrue(product.is_published)
        self.assertEqual(product.stock_quantity, 7)

        activated = self.admin_client.patch(
            detail_url,
            {'is_active': True},
            format='json',
        )
        category.refresh_from_db()
        self.assertEqual(activated.status_code, 200)
        self.assertTrue(category.is_active)
        self.assertFalse(category.is_deleted)

    def test_category_status_patch_is_admin_only_and_validates_boolean(self):
        category = Category.objects.create(name='Status Permission Category')
        detail_url = f'{self.list_url}{category.pk}/'

        anonymous = APIClient().patch(
            detail_url,
            {'is_active': False},
            format='json',
        )
        customer = self.customer_client.patch(
            detail_url,
            {'is_active': False},
            format='json',
        )
        invalid = self.admin_client.patch(
            detail_url,
            {'is_active': 'sometimes'},
            format='json',
        )

        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(customer.status_code, 403)
        self.assertEqual(invalid.status_code, 400)
        category.refresh_from_db()
        self.assertTrue(category.is_active)

    def test_category_status_controls_customer_visibility_and_reactivation(self):
        category = Category.objects.create(name='Visibility Category')
        product = Product.objects.create(
            name='Visibility Category Product',
            price=Decimal('250.00'),
            category=category,
            stock_quantity=4,
            is_published=True,
        )
        related = Product.objects.create(
            name='Related Visibility Product',
            price=Decimal('80.00'),
            category=category,
            stock_quantity=3,
            is_published=True,
        )
        unpublished = Product.objects.create(
            name='Unpublished Visibility Product',
            price=Decimal('75.00'),
            category=category,
            stock_quantity=4,
            is_published=False,
        )
        self.customer_client.post(
            '/api/cart/items/',
            {'product_id': product.pk, 'quantity': 1},
            format='json',
        )
        self.customer_client.post(
            '/api/wishlist/items/',
            {'product_id': product.pk},
            format='json',
        )
        admin_category_url = f'{self.list_url}{category.pk}/'
        product_list_url = '/api/products/'
        product_detail_url = f'{product_list_url}{product.slug}/'
        category_list_url = '/api/products/categories/'

        deactivated = self.admin_client.patch(
            admin_category_url,
            {'is_active': False},
            format='json',
        )
        self.assertEqual(deactivated.status_code, 200)
        product.refresh_from_db()
        unpublished.refresh_from_db()
        self.assertTrue(product.is_published)
        self.assertEqual(product.stock_quantity, 4)
        self.assertFalse(unpublished.is_published)

        listing = self.customer_client.get(product_list_url)
        search = self.customer_client.get(product_list_url, {'search': 'Visibility Category Product'})
        detail = self.customer_client.get(product_detail_url)
        categories = self.customer_client.get(category_list_url)
        cart = self.customer_client.get('/api/cart/')
        cart_add = self.customer_client.post(
            '/api/cart/items/',
            {'product_id': product.pk, 'quantity': 1},
            format='json',
        )
        wishlist = self.customer_client.get('/api/wishlist/')
        wishlist_add = self.customer_client.post(
            '/api/wishlist/items/',
            {'product_id': product.pk},
            format='json',
        )
        admin_products = self.admin_client.get(
            '/api/admin/products/',
            {'search': 'Visibility Category Product'},
        )

        self.assertNotIn(product.pk, {item['id'] for item in listing.data['products']})
        self.assertEqual(search.data['count'], 0)
        self.assertEqual(detail.status_code, 404)
        self.assertNotIn(category.pk, {item['id'] for item in categories.data['categories']})
        self.assertIsNone(cart.data['cart']['items'][0]['product'])
        self.assertIsNone(cart.data['cart']['items'][0]['unit_price'])
        self.assertIsNone(cart.data['cart']['items'][0]['item_subtotal'])
        self.assertEqual(cart.data['cart']['total'], '0.00')
        self.assertEqual(cart_add.status_code, 400)
        self.assertEqual(wishlist.data['wishlist']['items'][0]['availability'], 'unavailable')
        self.assertIsNone(wishlist.data['wishlist']['items'][0]['product'])
        self.assertEqual(wishlist_add.status_code, 400)
        self.assertEqual(admin_products.status_code, 200)
        self.assertEqual(admin_products.data['count'], 1)
        self.assertEqual(admin_products.data['products'][0]['id'], product.pk)

        activated = self.admin_client.patch(
            admin_category_url,
            {'is_active': True},
            format='json',
        )
        visible_products = self.customer_client.get(
            product_list_url,
            {'search': 'Visibility Category Product'},
        )
        visible_detail = self.customer_client.get(product_detail_url)
        visible_categories = self.customer_client.get(category_list_url)
        visible_cart = self.customer_client.get('/api/cart/')
        visible_wishlist = self.customer_client.get('/api/wishlist/')

        self.assertEqual(activated.status_code, 200)
        self.assertEqual(visible_products.data['count'], 1)
        self.assertEqual(visible_detail.status_code, 200)
        self.assertEqual(
            [item['id'] for item in visible_detail.data['related_products']],
            [related.pk],
        )
        self.assertIn(category.pk, {item['id'] for item in visible_categories.data['categories']})
        self.assertIsNotNone(visible_cart.data['cart']['items'][0]['product'])
        self.assertEqual(visible_wishlist.data['wishlist']['items'][0]['availability'], 'in_stock')
        self.assertIsNotNone(visible_wishlist.data['wishlist']['items'][0]['product'])
        self.assertFalse(Product.objects.get(pk=unpublished.pk).is_published)

    def test_duplicate_category_names_are_rejected_case_insensitively(self):
        Category.objects.create(name='Furniture')

        response = self.admin_client.post(
            self.list_url,
            {'name': 'fUrNiTuRe', 'slug': 'different-slug'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.data['success'])
        self.assertIn('name', response.data['errors'])

    def test_blank_names_are_rejected(self):
        for name in ('', '   '):
            with self.subTest(name=name):
                response = self.admin_client.post(
                    self.list_url,
                    {'name': name},
                    format='json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.data['success'])
                self.assertIn('name', response.data['errors'])

    def test_slug_conflict_is_rejected_even_when_original_category_is_deleted(self):
        original = Category.objects.create(name='Bedroom', slug='bedroom-furniture')
        original.delete()

        response = self.admin_client.post(
            self.list_url,
            {'name': 'Guest Bedroom', 'slug': 'bedroom-furniture'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.data['success'])
        self.assertIn('slug', response.data['errors'])

    def test_protected_fields_cannot_be_changed_by_api(self):
        category = Category.objects.create(name='Living Room')

        create_response = self.admin_client.post(
            self.list_url,
            {'name': 'Bedroom', 'is_deleted': True},
            format='json',
        )
        update_response = self.admin_client.patch(
            f'{self.list_url}{category.id}/',
            {'is_deleted': True},
            format='json',
        )

        self.assertEqual(create_response.status_code, 400)
        self.assertIn('is_deleted', create_response.data['errors'])
        self.assertEqual(update_response.status_code, 400)
        self.assertIn('is_deleted', update_response.data['errors'])
        category.refresh_from_db()
        self.assertFalse(category.is_deleted)

    def test_delete_soft_deletes_and_deleted_category_is_not_retrievable(self):
        category = Category.objects.create(name='Dining Room')
        detail_url = f'{self.list_url}{category.id}/'

        response = self.admin_client.delete(detail_url)
        category.refresh_from_db()
        repeated_delete = self.admin_client.delete(detail_url)
        detail_response = self.admin_client.get(detail_url)
        list_response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertTrue(category.is_deleted)
        self.assertFalse(category.is_active)
        self.assertTrue(Category.objects.filter(pk=category.pk).exists())
        self.assertEqual(repeated_delete.status_code, 404)
        self.assertEqual(detail_response.status_code, 404)
        self.assertEqual(detail_response.data['message'], 'Category not found.')
        self.assertEqual(list_response.data['count'], 0)

    def test_delete_returns_validation_error_when_products_depend_on_category(self):
        category = Category.objects.create(name='Dependent Category')
        Product.objects.create(
            name='Dependent Product',
            price=Decimal('150.00'),
            category=category,
            is_published=False,
        )

        response = self.admin_client.delete(f'{self.list_url}{category.id}/')
        category.refresh_from_db()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.data['success'])
        self.assertEqual(
            response.data['message'],
            'A category cannot be deleted while non-deleted products depend on it.',
        )
        self.assertIn('category', response.data['errors'])
        self.assertFalse(category.is_deleted)
        self.assertTrue(category.is_active)


class CloudinaryProductImageWorkflowTests(TestCase):
    def setUp(self):
        self.media_directory = tempfile.TemporaryDirectory()
        media_override = override_settings(
            MEDIA_ROOT=self.media_directory.name,
            STORAGES=CLOUDINARY_TEST_STORAGES,
        )
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.environment = patch.dict(os.environ, {
            'CLOUDINARY_CLOUD_NAME': 'test-cloud',
            'CLOUDINARY_API_KEY': 'test-key',
            'CLOUDINARY_API_SECRET': 'test-secret',
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)

        self.remote_assets = {}
        resource_patcher = patch(
            'common.storage.cloudinary.api.resource',
            side_effect=self.get_remote_asset,
        )
        upload_patcher = patch(
            'common.storage.cloudinary.uploader.upload',
            side_effect=self.upload_remote_asset,
        )
        destroy_patcher = patch(
            'common.storage.cloudinary.uploader.destroy',
            side_effect=self.delete_remote_asset,
        )
        self.resource_mock = resource_patcher.start()
        self.upload_mock = upload_patcher.start()
        self.destroy_mock = destroy_patcher.start()
        self.addCleanup(resource_patcher.stop)
        self.addCleanup(upload_patcher.stop)
        self.addCleanup(destroy_patcher.stop)

        admin = User.objects.create_user(
            username='cloud-product-admin',
            email='cloud-product-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        category = Category.objects.create(name='Cloud Product Image Category')
        self.product = Product.objects.create(
            name='Cloud Product Image Product',
            price=Decimal('25.00'),
            category=category,
        )
        self.client = APIClient()
        self.client.force_authenticate(admin)

    def get_remote_asset(self, public_id, **kwargs):
        if public_id not in self.remote_assets:
            raise NotFound('not found')
        return {
            'public_id': public_id,
            'resource_type': 'image',
            'bytes': 1,
        }

    def upload_remote_asset(self, file, folder, public_id, **kwargs):
        complete_public_id = f'{folder}/{public_id}'
        self.remote_assets[complete_public_id] = True
        return {
            'public_id': complete_public_id,
            'resource_type': 'image',
            'secure_url': 'https://res.cloudinary.com/test-cloud/image/upload/test.jpg',
        }

    def delete_remote_asset(self, public_id, **kwargs):
        self.remote_assets.pop(public_id, None)
        return {'result': 'ok'}

    @staticmethod
    def make_image():
        image_data = BytesIO()
        Image.new('RGB', (120, 120), color='gray').save(image_data, format='JPEG')
        return SimpleUploadedFile(
            'cloud-product.jpg',
            image_data.getvalue(),
            content_type='image/jpeg',
        )

    def test_product_image_upload_and_delete_use_cloudinary_without_local_files(self):
        response = self.client.post(
            f'/api/admin/products/{self.product.pk}/images/',
            {
                'images': [self.make_image()],
                'metadata': json.dumps([{'alt_text': 'Front view', 'is_primary': True}]),
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, 201, response.data)
        image = ProductImage.objects.get(product=self.product)
        storage = image.image.storage
        stored_name = image.image.name
        public_id = storage._asset(stored_name)[3]
        self.assertIn(public_id, self.remote_assets)
        self.assertTrue(response.data['images'][0]['image'].startswith(
            'https://res.cloudinary.com/test-cloud/'
        ))
        self.assertEqual(self.upload_mock.call_count, 1)

        replacement_response = self.client.post(
            f'/api/admin/products/{self.product.pk}/images/',
            {
                'images': [self.make_image()],
                'metadata': json.dumps([{'alt_text': 'Replacement view', 'sort_order': 1}]),
            },
            format='multipart',
        )
        self.assertEqual(replacement_response.status_code, 201, replacement_response.data)
        self.assertEqual(self.upload_mock.call_count, 2)

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            deleted = self.client.delete(
                f'/api/admin/products/{self.product.pk}/images/{image.pk}/'
            )

        self.assertEqual(deleted.status_code, 200, deleted.data)
        self.assertEqual(len(callbacks), 1)
        self.assertFalse(ProductImage.objects.filter(pk=image.pk).exists())
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 1)
        self.assertNotIn(public_id, self.remote_assets)
        self.assertEqual(self.destroy_mock.call_args.args[0], public_id)
        self.assertEqual(
            sum(len(files) for _, _, files in os.walk(self.media_directory.name)),
            0,
        )
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_published)
