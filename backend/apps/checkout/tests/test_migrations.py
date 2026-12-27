from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import TestCase

from apps.checkout.models import CheckoutIntent, CheckoutIntentItem

checkout_initial_migration = import_module('apps.checkout.migrations.0001_initial')


class CheckoutOwnershipMigrationTests(TestCase):
    models = ('checkoutintent', 'checkoutintentitem')

    def setUp(self):
        ContentType.objects.filter(
            app_label__in=('orders', 'checkout'),
            model__in=self.models,
        ).delete()

    def migration_context(self):
        apps = SimpleNamespace(
            get_model=lambda app_label, model_name: ContentType,
        )
        schema_editor = SimpleNamespace(connection=connection)
        return apps, schema_editor

    def test_tables_keep_their_orders_database_names(self):
        self.assertEqual(CheckoutIntent._meta.db_table, 'orders_checkoutintent')
        self.assertEqual(CheckoutIntentItem._meta.db_table, 'orders_checkoutintentitem')

    def test_content_type_transfer_preserves_ids_and_permission_links(self):
        source_intent = ContentType.objects.create(app_label='orders', model='checkoutintent')
        source_item = ContentType.objects.create(app_label='orders', model='checkoutintentitem')
        permission = Permission.objects.create(
            name='Can add checkout intent',
            codename='add_checkoutintent',
            content_type=source_intent,
        )

        apps, schema_editor = self.migration_context()
        checkout_initial_migration.transfer_checkout_content_types(apps, schema_editor)

        source_intent.refresh_from_db()
        source_item.refresh_from_db()
        permission.refresh_from_db()
        self.assertEqual(source_intent.app_label, 'checkout')
        self.assertEqual(source_item.app_label, 'checkout')
        self.assertEqual(permission.content_type_id, source_intent.pk)

    def test_collision_aborts_before_relabeling_either_source(self):
        source_intent = ContentType.objects.create(app_label='orders', model='checkoutintent')
        ContentType.objects.create(app_label='checkout', model='checkoutintent')
        source_item = ContentType.objects.create(app_label='orders', model='checkoutintentitem')

        apps, schema_editor = self.migration_context()
        with self.assertRaises(RuntimeError):
            checkout_initial_migration.transfer_checkout_content_types(apps, schema_editor)

        source_intent.refresh_from_db()
        source_item.refresh_from_db()
        self.assertEqual(source_intent.app_label, 'orders')
        self.assertEqual(source_item.app_label, 'orders')
