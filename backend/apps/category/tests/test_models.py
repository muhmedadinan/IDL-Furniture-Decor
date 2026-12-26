from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from apps.category.models import Category
from apps.products.models import Product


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
