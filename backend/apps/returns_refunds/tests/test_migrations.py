from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import TestCase

from apps.returns_refunds.models import CustomerRefundRequest

returns_refunds_initial_migration = import_module('apps.returns_refunds.migrations.0001_initial')


class ReturnsRefundsOwnershipMigrationTests(TestCase):
    model_name = 'customerrefundrequest'

    def setUp(self):
        ContentType.objects.filter(
            app_label__in=('orders', 'returns_refunds'),
            model=self.model_name,
        ).delete()

    def migration_context(self):
        apps = SimpleNamespace(
            get_model=lambda app_label, model_name: ContentType,
        )
        schema_editor = SimpleNamespace(connection=connection)
        return apps, schema_editor

    def test_table_keeps_legacy_database_name(self):
        self.assertEqual(
            CustomerRefundRequest._meta.db_table,
            'catalog_customerrefundrequest',
        )

    def test_content_type_transfer_preserves_id_and_permission_links(self):
        source = ContentType.objects.create(app_label='orders', model=self.model_name)
        permission = Permission.objects.create(
            name='Can view customer refund request',
            codename='view_customerrefundrequest',
            content_type=source,
        )

        apps, schema_editor = self.migration_context()
        returns_refunds_initial_migration.transfer_refund_request_content_type(
            apps, schema_editor,
        )

        source.refresh_from_db()
        permission.refresh_from_db()
        self.assertEqual(source.app_label, 'returns_refunds')
        self.assertEqual(permission.content_type_id, source.pk)

    def test_collision_aborts_before_relabeling_source(self):
        source = ContentType.objects.create(app_label='orders', model=self.model_name)
        ContentType.objects.create(app_label='returns_refunds', model=self.model_name)

        apps, schema_editor = self.migration_context()
        with self.assertRaises(RuntimeError):
            returns_refunds_initial_migration.transfer_refund_request_content_type(
                apps, schema_editor,
            )

        source.refresh_from_db()
        self.assertEqual(source.app_label, 'orders')
