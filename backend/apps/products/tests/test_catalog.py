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

from apps.auth.models import User
from apps.category.models import Category
from apps.inventory.models import InventoryMovement
from common.constants import MAX_CART_ITEM_QUANTITY
from apps.products.constants import (
    MAX_PRODUCT_IMAGES,
    MAX_PRODUCT_IMAGE_SIZE,
)
from apps.products.models import (
    Product,
    ProductImage,
)
from apps.wishlist.models import Wishlist, WishlistItem
from apps.products.serializers import (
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

    def test_listing_uses_available_stock_after_restrictions(self):
        fully_restricted = self.make_product('Fully Restricted Stock', stock_quantity=5)
        quarantined = self.make_product('Fully Quarantined Stock', stock_quantity=5)
        non_saleable = self.make_product('Fully Non Saleable Stock', stock_quantity=5)
        partial = self.make_product('Partly Available Stock', stock_quantity=10)
        Product._base_manager.filter(pk=fully_restricted.pk).update(quarantined_quantity=5)
        Product._base_manager.filter(pk=quarantined.pk).update(quarantined_quantity=5)
        Product._base_manager.filter(pk=non_saleable.pk).update(non_saleable_quantity=5)
        Product._base_manager.filter(pk=partial.pk).update(
            quarantined_quantity=3,
            non_saleable_quantity=2,
        )

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        serialized = {item['id']: item for item in response.data['products']}
        for unavailable in (fully_restricted, quarantined, non_saleable):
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
            ('Fully Restricted Detail Stock', 5, {'quarantined_quantity': 5}, 0, 'out_of_stock'),
            ('Quarantined Detail Stock', 5, {'quarantined_quantity': 5}, 0, 'out_of_stock'),
            ('Non Saleable Detail Stock', 5, {'non_saleable_quantity': 5}, 0, 'out_of_stock'),
            (
                'Partly Available Detail Stock',
                10,
                {
                    'quarantined_quantity': 2,
                    'non_saleable_quantity': 1,
                },
                7,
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
        restricted = self.make_product('Restricted Suggestion', stock_quantity=5)
        Product._base_manager.filter(pk=restricted.pk).update(quarantined_quantity=5)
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

    def test_batch_upload_cleanup_continues_after_cloudinary_delete_error(self):
        uploaded_ids = []
        original_upload = self.upload_remote_asset
        original_delete = self.delete_remote_asset
        original_do_insert = ProductImage._do_insert
        insert_calls = 0

        def track_upload(file, folder, public_id, **kwargs):
            result = original_upload(file, folder, public_id, **kwargs)
            uploaded_ids.append(result['public_id'])
            return result

        def fail_first_cleanup_delete(public_id, **kwargs):
            if uploaded_ids and public_id == uploaded_ids[0]:
                raise RuntimeError('simulated cleanup failure')
            return original_delete(public_id, **kwargs)

        def fail_third_insert(instance, *args, **kwargs):
            nonlocal insert_calls
            insert_calls += 1
            if insert_calls == 3:
                raise IntegrityError('simulated failure')
            return original_do_insert(instance, *args, **kwargs)

        self.upload_mock.side_effect = track_upload
        self.destroy_mock.side_effect = fail_first_cleanup_delete

        with (
            patch.object(ProductImage, '_do_insert', new=fail_third_insert),
            self.assertLogs('apps.products.views', level='WARNING') as view_logs,
        ):
            response = self.client.post(
                f'/api/admin/products/{self.product.pk}/images/',
                {'images': [self.make_image(), self.make_image(), self.make_image()]},
                format='multipart',
            )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(len(uploaded_ids), 3)
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 0)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(len(attempted_deletes), 3)
        self.assertEqual(set(attempted_deletes), set(uploaded_ids))
        self.assertIn(uploaded_ids[0], self.remote_assets)
        self.assertNotIn(uploaded_ids[1], self.remote_assets)
        self.assertNotIn(uploaded_ids[2], self.remote_assets)
        combined_logs = ' '.join(view_logs.output)
        self.assertIn('CloudinaryStorageError', combined_logs)
        self.assertNotIn('simulated cleanup failure', combined_logs)

    def test_batch_upload_runs_outside_transaction_and_keeps_product_path(self):
        baseline_depth = len(connections['default'].atomic_blocks)
        upload_depths = []
        persist_depths = []
        uploaded_bytes = []
        original_upload = self.upload_remote_asset
        original_save_base = ProductImage.save_base

        def record_upload(file, folder, public_id, **kwargs):
            upload_depths.append(len(connections['default'].atomic_blocks))
            if hasattr(file, 'seek'):
                file.seek(0)
            uploaded_bytes.append(file.read())
            return original_upload(file, folder, public_id, **kwargs)

        def record_save_base(instance, *args, **kwargs):
            persist_depths.append(len(connections['default'].atomic_blocks))
            return original_save_base(instance, *args, **kwargs)

        self.upload_mock.side_effect = record_upload
        exif = Image.Exif()
        exif[0x0112] = 6
        exif_jpeg = ProductImageModelTests.make_image(
            name='first.jpg', image_format='JPEG', size=(200, 120), exif=exif,
        )
        png_image = ProductImageModelTests.make_image(name='second.png', image_format='PNG')

        with patch.object(ProductImage, 'save_base', new=record_save_base):
            response = self.client.post(
                f'/api/admin/products/{self.product.pk}/images/',
                {
                    'images': [exif_jpeg, png_image],
                    'metadata': json.dumps([
                        {'alt_text': 'Second order', 'sort_order': 2, 'is_primary': False},
                        {'alt_text': 'Primary view', 'sort_order': 0, 'is_primary': True},
                    ]),
                },
                format='multipart',
            )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(upload_depths, [baseline_depth, baseline_depth])
        self.assertTrue(all(depth > baseline_depth for depth in persist_depths))
        self.assertEqual(
            [img['alt_text'] for img in response.data['images']],
            ['Primary view', 'Second order'],
        )
        self.assertEqual(
            [img['is_primary'] for img in response.data['images']],
            [True, False],
        )
        images = list(ProductImage.objects.filter(product=self.product).order_by('sort_order', 'id'))
        self.assertEqual(len(images), 2)
        for img in images:
            self.assertRegex(
                img.image.name,
                rf'^product_images/product_{self.product.pk}/[0-9a-f]{{32}}\.(jpg|png)$',
            )
        with Image.open(BytesIO(uploaded_bytes[0])) as processed:
            self.assertEqual(processed.size, (120, 200))
            self.assertNotIn(0x0112, processed.getexif())

    def test_batch_upload_cleans_up_when_product_soft_deleted_before_locked_tx(self):
        uploaded_ids = []
        original_upload = self.upload_remote_asset

        def upload_then_soft_delete(file, folder, public_id, **kwargs):
            result = original_upload(file, folder, public_id, **kwargs)
            uploaded_ids.append(result['public_id'])
            if len(uploaded_ids) == 2:
                Product._base_manager.filter(pk=self.product.pk).update(is_deleted=True)
            return result

        self.upload_mock.side_effect = upload_then_soft_delete

        response = self.client.post(
            f'/api/admin/products/{self.product.pk}/images/',
            {'images': [self.make_image(), self.make_image()]},
            format='multipart',
        )

        self.assertEqual(response.status_code, 404, response.data)
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 0)
        self.assertEqual(len(uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(uploaded_ids))
        self.assertEqual(self.remote_assets, {})

    def test_batch_upload_cleans_up_when_limit_filled_before_locked_tx(self):
        uploaded_ids = []
        original_upload = self.upload_remote_asset

        def upload_then_fill_limit(file, folder, public_id, **kwargs):
            result = original_upload(file, folder, public_id, **kwargs)
            uploaded_ids.append(result['public_id'])
            if len(uploaded_ids) == 2:
                for index in range(MAX_PRODUCT_IMAGES - 1):
                    existing = ProductImage(product=self.product, sort_order=index)
                    existing.image.name = f'product_images/product_{self.product.pk}/existing_{index}.jpg'
                    existing.image._committed = True
                    existing.save(force_insert=True)
            return result

        self.upload_mock.side_effect = upload_then_fill_limit

        response = self.client.post(
            f'/api/admin/products/{self.product.pk}/images/',
            {'images': [self.make_image(), self.make_image()]},
            format='multipart',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('images', response.data['errors'])
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), MAX_PRODUCT_IMAGES - 1)
        self.assertEqual(len(uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(uploaded_ids))
        self.assertEqual(self.remote_assets, {})

    def test_batch_upload_cleans_up_when_primary_set_before_locked_tx(self):
        uploaded_ids = []
        original_upload = self.upload_remote_asset

        def upload_then_set_primary(file, folder, public_id, **kwargs):
            result = original_upload(file, folder, public_id, **kwargs)
            uploaded_ids.append(result['public_id'])
            if len(uploaded_ids) == 2:
                existing = ProductImage(product=self.product, is_primary=True, sort_order=0)
                existing.image.name = f'product_images/product_{self.product.pk}/existing_primary.jpg'
                existing.image._committed = True
                existing.save(force_insert=True)
            return result

        self.upload_mock.side_effect = upload_then_set_primary

        response = self.client.post(
            f'/api/admin/products/{self.product.pk}/images/',
            {
                'images': [self.make_image(), self.make_image()],
                'metadata': json.dumps([
                    {'is_primary': True, 'sort_order': 1},
                    {'is_primary': False, 'sort_order': 2},
                ]),
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('metadata', response.data['errors'])
        existing = ProductImage.objects.filter(product=self.product)
        self.assertEqual(existing.count(), 1)
        self.assertTrue(existing.get().is_primary)
        self.assertEqual(existing.get().image.name, f'product_images/product_{self.product.pk}/existing_primary.jpg')
        self.assertEqual(len(uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(uploaded_ids))
        self.assertEqual(self.remote_assets, {})

    def test_batch_upload_cleans_up_prior_uploads_on_mid_batch_upload_failure(self):
        uploaded_ids = []
        original_upload = self.upload_remote_asset

        def fail_third_upload(file, folder, public_id, **kwargs):
            if len(uploaded_ids) == 2:
                raise RuntimeError('simulated upload failure')
            result = original_upload(file, folder, public_id, **kwargs)
            uploaded_ids.append(result['public_id'])
            return result

        self.upload_mock.side_effect = fail_third_upload

        response = self.client.post(
            f'/api/admin/products/{self.product.pk}/images/',
            {'images': [self.make_image(), self.make_image(), self.make_image()]},
            format='multipart',
        )

        self.assertEqual(response.status_code, 500, response.data)
        self.assertNotIn('simulated upload failure', str(response.data))
        self.assertEqual(ProductImage.objects.filter(product=self.product).count(), 0)
        self.assertEqual(len(uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(uploaded_ids))
        self.assertEqual(self.remote_assets, {})


class CloudinaryProductCreateWorkflowTests(TestCase):
    url = '/api/admin/products/'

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
        self.uploaded_ids = []
        self.uploaded_bytes = []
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
            username='cloud-create-admin',
            email='cloud-create-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.category = Category.objects.create(name='Cloud Create Category')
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
        self.uploaded_ids.append(complete_public_id)
        if hasattr(file, 'seek'):
            file.seek(0)
        self.uploaded_bytes.append(file.read())
        return {
            'public_id': complete_public_id,
            'resource_type': 'image',
            'secure_url': 'https://res.cloudinary.com/test-cloud/image/upload/test.jpg',
        }

    def delete_remote_asset(self, public_id, **kwargs):
        self.remote_assets.pop(public_id, None)
        return {'result': 'ok'}

    def post_product(self, files, metadata=None, **overrides):
        payload = {
            'name': 'Cloud Oak Table',
            'price': '499.99',
            'category': self.category.pk,
            'stock_quantity': 5,
            'description': 'Solid oak dining table.',
            'images': files,
            **overrides,
        }
        if metadata is not None:
            payload['metadata'] = json.dumps(metadata)
        return self.client.post(self.url, payload, format='multipart')

    @staticmethod
    def make_exif_jpeg(name='oriented.jpg'):
        exif = Image.Exif()
        exif[0x0112] = 6
        return ProductImageModelTests.make_image(
            name=name,
            image_format='JPEG',
            size=(200, 120),
            exif=exif,
        )

    def test_create_uploads_outside_transaction_processes_exif_and_preserves_order(self):
        baseline_depth = len(connections['default'].atomic_blocks)
        upload_depths = []
        persist_depths = []
        original_upload = self.upload_remote_asset
        original_save_base = ProductImage.save_base

        def record_upload(file, folder, public_id, **kwargs):
            upload_depths.append(len(connections['default'].atomic_blocks))
            return original_upload(file, folder, public_id, **kwargs)

        def record_save_base(instance, *args, **kwargs):
            persist_depths.append(len(connections['default'].atomic_blocks))
            return original_save_base(instance, *args, **kwargs)

        self.upload_mock.side_effect = record_upload

        with patch.object(ProductImage, 'save_base', new=record_save_base):
            response = self.post_product(
                files=[
                    self.make_exif_jpeg('first.jpg'),
                    ProductImageModelTests.make_image('second.png', image_format='PNG'),
                ],
                metadata=[
                    {'alt_text': 'First view', 'sort_order': 2, 'is_primary': False},
                    {'alt_text': 'Primary view', 'sort_order': 0, 'is_primary': True},
                ],
            )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(upload_depths, [baseline_depth, baseline_depth])
        self.assertTrue(all(depth > baseline_depth for depth in persist_depths))

        product = Product.objects.get(name='Cloud Oak Table')
        images = list(ProductImage.objects.filter(product=product).order_by('sort_order', 'id'))
        self.assertEqual(len(images), 2)
        self.assertEqual([img.alt_text for img in images], ['Primary view', 'First view'])
        self.assertEqual([img.is_primary for img in images], [True, False])
        for img in images:
            self.assertRegex(img.image.name, r'^product_images/batch_[0-9a-f]{32}/[0-9a-f]{32}\.(jpg|png)$')
        self.assertEqual(
            InventoryMovement.objects.filter(
                product=product,
                reason_code='initial_stock',
                physical_delta=5,
            ).count(),
            1,
        )
        with Image.open(BytesIO(self.uploaded_bytes[0])) as processed:
            self.assertEqual(processed.size, (120, 200))
            self.assertNotIn(0x0112, processed.getexif())

    def test_create_cleans_up_uploads_when_category_deactivated_before_locked_tx(self):
        original_upload = self.upload_remote_asset

        def upload_then_deactivate(file, folder, public_id, **kwargs):
            result = original_upload(file, folder, public_id, **kwargs)
            if len(self.uploaded_ids) == 2:
                Category.objects.filter(pk=self.category.pk).update(is_active=False)
            return result

        self.upload_mock.side_effect = upload_then_deactivate

        response = self.post_product(files=[
            ProductImageModelTests.make_image('first.jpg'),
            ProductImageModelTests.make_image('second.jpg'),
        ])

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('category', response.data['errors'])
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductImage.objects.exists())
        self.assertFalse(InventoryMovement.objects.exists())
        self.assertEqual(len(self.uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(self.uploaded_ids))
        self.assertEqual(self.remote_assets, {})

    def test_create_cleans_up_prior_uploads_on_mid_batch_upload_failure(self):
        original_upload = self.upload_remote_asset

        def fail_third_upload(file, folder, public_id, **kwargs):
            if len(self.uploaded_ids) == 2:
                raise RuntimeError('simulated upload failure')
            return original_upload(file, folder, public_id, **kwargs)

        self.upload_mock.side_effect = fail_third_upload

        response = self.post_product(files=[
            ProductImageModelTests.make_image('first.jpg'),
            ProductImageModelTests.make_image('second.jpg'),
            ProductImageModelTests.make_image('third.jpg'),
        ])

        self.assertEqual(response.status_code, 500, response.data)
        self.assertNotIn('simulated upload failure', str(response.data))
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductImage.objects.exists())
        self.assertFalse(InventoryMovement.objects.exists())
        self.assertEqual(len(self.uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(self.uploaded_ids))
        self.assertEqual(self.remote_assets, {})

    def test_create_rolls_back_and_cleans_up_uploads_on_db_persistence_failure(self):
        with patch.object(ProductImage, 'save_base', side_effect=IntegrityError('simulated failure')):
            response = self.post_product(files=[
                ProductImageModelTests.make_image('first.jpg'),
                ProductImageModelTests.make_image('second.jpg'),
            ])

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductImage.objects.exists())
        self.assertFalse(InventoryMovement.objects.exists())
        self.assertEqual(len(self.uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(self.uploaded_ids))
        self.assertEqual(self.remote_assets, {})

    def test_create_cleanup_failure_continues_and_preserves_original_response(self):
        original_delete = self.delete_remote_asset

        def fail_first_delete(public_id, **kwargs):
            if self.uploaded_ids and public_id == self.uploaded_ids[0]:
                raise RuntimeError('simulated cleanup failure')
            return original_delete(public_id, **kwargs)

        self.destroy_mock.side_effect = fail_first_delete

        with (
            patch.object(ProductImage, 'save_base', side_effect=IntegrityError('simulated failure')),
            self.assertLogs('apps.products.views', level='WARNING') as view_logs,
        ):
            response = self.post_product(files=[
                ProductImageModelTests.make_image('first.jpg'),
                ProductImageModelTests.make_image('second.jpg'),
            ])

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductImage.objects.exists())
        self.assertFalse(InventoryMovement.objects.exists())
        self.assertEqual(len(self.uploaded_ids), 2)
        attempted_deletes = [call.args[0] for call in self.destroy_mock.call_args_list]
        self.assertEqual(set(attempted_deletes), set(self.uploaded_ids))
        self.assertIn(self.uploaded_ids[0], self.remote_assets)
        self.assertNotIn(self.uploaded_ids[1], self.remote_assets)
        combined_logs = ' '.join(view_logs.output)
        self.assertIn('CloudinaryStorageError', combined_logs)
        self.assertNotIn('simulated cleanup failure', combined_logs)

