from importlib import import_module
from types import SimpleNamespace

from django.apps import apps as django_apps
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.operations.special import SeparateDatabaseAndState
from django.db.models import ManyToManyField
from django.db.models.deletion import PROTECT
from django.test import TestCase

from apps.category.models import Category
from apps.offers.models import Offer
from apps.products.models import Product


category_migration = import_module('apps.category.migrations.0001_initial')
product_migration = import_module(
    'apps.products.migrations.0019_transfer_category_state',
)
offers_migration = import_module(
    'apps.offers.migrations.0002_transfer_category_relation_state',
)


class CategoryMigrationTests(TestCase):
    def test_existing_table_and_relationship_metadata_are_preserved(self):
        self.assertEqual(Category._meta.db_table, 'catalog_category')

        product_category = Product._meta.get_field('category')
        self.assertIs(product_category.remote_field.model, Category)
        self.assertIs(product_category.remote_field.on_delete, PROTECT)
        self.assertEqual(product_category.remote_field.related_name, 'products')

        offer_categories = Offer._meta.get_field('eligible_categories')
        self.assertIsInstance(offer_categories, ManyToManyField)
        self.assertIs(offer_categories.remote_field.model, Category)
        self.assertEqual(
            offer_categories.remote_field.through._meta.db_table,
            'offers_offer_eligible_categories',
        )

        for migration in (category_migration, product_migration, offers_migration):
            state_only_operation = migration.Migration.operations[0]
            self.assertIsInstance(
                state_only_operation,
                SeparateDatabaseAndState,
            )
            self.assertEqual(state_only_operation.database_operations, [])

    def test_content_type_transfer_preserves_identity_and_permissions(self):
        ContentType.objects.filter(
            app_label__in=('catalog', 'category'),
            model='category',
        ).delete()
        source = ContentType.objects.create(app_label='catalog', model='category')
        permission = Permission.objects.create(
            content_type=source,
            codename='test_category_identity',
            name='Can test category identity',
        )
        group = Group.objects.create(name='category-identity-test-group')
        group.permissions.add(permission)

        category_migration.transfer_category_content_type(
            django_apps,
            SimpleNamespace(connection=connection),
        )

        transferred = ContentType.objects.get(pk=source.pk)
        permission.refresh_from_db()
        self.assertEqual(transferred.app_label, 'category')
        self.assertEqual(transferred.model, 'category')
        self.assertEqual(permission.content_type_id, source.pk)
        self.assertTrue(group.permissions.filter(pk=permission.pk).exists())

    def test_content_type_collision_aborts_without_changing_either_row(self):
        ContentType.objects.filter(
            app_label__in=('catalog', 'category'),
            model='category',
        ).delete()
        source = ContentType.objects.create(app_label='catalog', model='category')
        destination = ContentType.objects.create(app_label='category', model='category')

        with self.assertRaises(RuntimeError):
            category_migration.transfer_category_content_type(
                django_apps,
                SimpleNamespace(connection=connection),
            )

        source.refresh_from_db()
        destination.refresh_from_db()
        self.assertEqual(source.app_label, 'catalog')
        self.assertEqual(destination.app_label, 'category')
