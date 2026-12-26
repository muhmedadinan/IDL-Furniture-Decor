from importlib import import_module
from types import SimpleNamespace
from decimal import Decimal
from unittest import TestCase as PythonTestCase
from unittest.mock import Mock
from uuid import uuid4
from django.db import connections
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase
from django.test.utils import override_settings
from django.utils import timezone

from apps.addresses.models import Address
from apps.auth.models import User
from apps.category.models import Category
from apps.orders.models import Order

from apps.products.models import (
    CommerceConfiguration,
    Product,
)
from apps.payments.tests.helpers import create_legacy_pending_order
from apps.payments.models import PaymentAttempt, PaymentEvent, Refund


payment_migration = import_module('apps.products.migrations.0010_payment_lifecycle_foundation')


class PaymentLifecycleBackfillTests(TestCase):
    def setUp(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.customer = User.objects.create_user(
            username='payment-migration-customer',
            email='payment-migration-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.address = Address.objects.create(
            user=self.customer,
            full_name='Payment Migration Recipient',
            phone_number='9876543210',
            address_line_1='7 Migration Road',
            city='Kochi',
            state='Kerala',
            postal_code='682001',
            country='India',
        )
        category = Category.objects.create(name='Payment Migration Category')
        self.product = Product.objects.create(
            name='Payment Migration Product',
            price=Decimal('100.00'),
            category=category,
            stock_quantity=10,
            maximum_quantity_per_customer=5,
            is_published=True,
        )

    def make_legacy_order(self, *, payment_status, status, capture_id):
        order = create_legacy_pending_order(
            customer=self.customer,
            address=self.address,
            product=self.product,
            shipping=Decimal('50.00'),
        )
        PaymentAttempt.objects.filter(order=order).delete()
        now = timezone.now()
        updates = {
            'payment_status': payment_status,
            'status': status,
            'payment_verification_reference': capture_id,
            'payment_verified_at': timezone.now() if capture_id is not None else None,
        }
        if status == Order.Status.CONFIRMED:
            updates['confirmed_at'] = now
        elif status == Order.Status.EXPIRED:
            updates['expired_at'] = now
        elif status == Order.Status.CANCELLED:
            updates.update({
                'cancelled_at': now,
                'cancellation_reason': 'Legacy order was cancelled.',
            })
        Order._base_manager.filter(pk=order.pk).update(**updates)
        return Order.objects.get(pk=order.pk)

    def project_apps_at(self, migration):
        return MigrationExecutor(connections['default']).loader.project_state(
            [migration],
        ).apps

    def run_backfill(self):
        pre_payment_apps = self.project_apps_at(
            ('catalog', '0009_finalize_inventory_movement_constraints'),
        )
        payment_apps = self.project_apps_at(
            ('catalog', '0010_payment_lifecycle_foundation'),
        )
        payment_migration.validate_legacy_payment_data(
            pre_payment_apps,
            SimpleNamespace(connection=SimpleNamespace(alias='default')),
        )
        payment_migration.backfill_existing_payment_records(
            payment_apps,
            SimpleNamespace(connection=SimpleNamespace(alias='default')),
        )

    def assert_reconciliation_only(self, order):
        capture = PaymentEvent.objects.get(order=order)
        self.assertEqual(
            capture.processing_status,
            PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED,
        )
        self.assertIn(order.payment_status, capture.reconciliation_note)
        self.assertIn(order.status, capture.reconciliation_note)
        self.assertFalse(Refund.objects.filter(order=order).exists())
        self.assertEqual(order.payment_attempts.count(), 1)
        self.assertEqual(order.payment_attempts.get().status, PaymentAttempt.Status.CAPTURED)

    def test_refund_pending_order_is_flagged_without_actionable_refund(self):
        order = self.make_legacy_order(
            payment_status=Order.PaymentStatus.REFUND_PENDING,
            status=Order.Status.EXPIRED,
            capture_id='legacy-refund-pending-capture',
        )
        self.run_backfill()
        self.assert_reconciliation_only(order)

    def test_partially_refunded_order_is_flagged_without_assuming_amount(self):
        order = self.make_legacy_order(
            payment_status=Order.PaymentStatus.PARTIALLY_REFUNDED,
            status=Order.Status.CONFIRMED,
            capture_id='legacy-partial-capture',
        )
        self.run_backfill()
        self.assert_reconciliation_only(order)

    def test_refunded_order_is_flagged_without_actionable_refund(self):
        order = self.make_legacy_order(
            payment_status=Order.PaymentStatus.REFUNDED,
            status=Order.Status.CONFIRMED,
            capture_id='legacy-refunded-capture',
        )
        self.run_backfill()
        self.assert_reconciliation_only(order)

    def test_cancelled_paid_order_is_flagged_for_manual_reconciliation(self):
        order = self.make_legacy_order(
            payment_status=Order.PaymentStatus.PAID,
            status=Order.Status.CANCELLED,
            capture_id='legacy-cancelled-paid-capture',
        )
        self.run_backfill()
        self.assert_reconciliation_only(order)

    def test_ordinary_paid_order_preserves_capture_without_refund_request(self):
        order = self.make_legacy_order(
            payment_status=Order.PaymentStatus.PAID,
            status=Order.Status.CONFIRMED,
            capture_id='legacy-paid-capture',
        )
        self.run_backfill()
        capture = PaymentEvent.objects.get(order=order)
        self.assertEqual(capture.provider_capture_id, 'legacy-paid-capture')
        self.assertEqual(capture.processing_status, PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED)
        self.assertEqual(capture.reconciliation_note, '')
        self.assertFalse(Refund.objects.filter(order=order).exists())

    def test_authorized_legacy_order_attempt_remains_authorized(self):
        order = self.make_legacy_order(
            payment_status=Order.PaymentStatus.AUTHORIZED,
            status=Order.Status.PENDING_PAYMENT,
            capture_id=None,
        )
        self.run_backfill()
        attempt = PaymentAttempt.objects.get(order=order)
        self.assertEqual(attempt.status, PaymentAttempt.Status.AUTHORIZED)
        self.assertFalse(PaymentEvent.objects.filter(order=order).exists())

    def test_failed_legacy_order_attempt_remains_failed(self):
        order = self.make_legacy_order(
            payment_status=Order.PaymentStatus.FAILED,
            status=Order.Status.PENDING_PAYMENT,
            capture_id=None,
        )
        self.run_backfill()
        attempt = PaymentAttempt.objects.get(order=order)
        self.assertEqual(attempt.status, PaymentAttempt.Status.FAILED)
        self.assertFalse(PaymentEvent.objects.filter(order=order).exists())

    def test_empty_and_whitespace_capture_references_fail_validation(self):
        pre_payment_apps = self.project_apps_at(
            ('catalog', '0009_finalize_inventory_movement_constraints'),
        )
        for suffix, reference in enumerate(('', '   ')):
            with self.subTest(reference=repr(reference)):
                order = self.make_legacy_order(
                    payment_status=Order.PaymentStatus.PAID,
                    status=Order.Status.CONFIRMED,
                    capture_id=f'valid-capture-before-invalid-{suffix}',
                )
                Order._base_manager.filter(pk=order.pk).update(
                    payment_verification_reference=reference,
                )
                with self.assertRaisesRegex(RuntimeError, f'Order {order.pk}'):
                    payment_migration.validate_legacy_payment_data(
                        pre_payment_apps,
                        SimpleNamespace(connection=SimpleNamespace(alias='default')),
                    )
                self.assertFalse(PaymentAttempt.objects.filter(order=order).exists())
                self.assertFalse(PaymentEvent.objects.filter(order=order).exists())

    def test_verified_order_without_timestamp_fails_validation(self):
        legacy_order = SimpleNamespace(
            pk=987654,
            payment_method=Order.PaymentMethod.RAZORPAY,
            payment_status=Order.PaymentStatus.PAID,
            payment_verification_reference='capture-missing-verification-time',
            payment_verified_at=None,
        )
        migration_apps = Mock()
        migration_apps.get_model.return_value.objects.using.return_value.order_by.return_value.iterator.return_value = iter(
            [legacy_order],
        )

        with self.assertRaisesRegex(RuntimeError, f'Order {legacy_order.pk}'):
            payment_migration.validate_legacy_payment_data(
                migration_apps,
                SimpleNamespace(connection=SimpleNamespace(alias='default')),
            )


class PaymentLifecycleMigrationExecutorTests(PythonTestCase):
    pre_payment_migration = ('catalog', '0009_finalize_inventory_movement_constraints')
    payment_migration = ('catalog', '0010_payment_lifecycle_foundation')
    commerce_configuration_migration = ('catalog', '0011_commerceconfiguration')

    def setUp(self):
        super().setUp()
        self.connection_alias = f'payment_migration_test_{uuid4().hex}'
        self.migration_settings_override = override_settings(
            MIGRATION_MODULES={'catalog': 'apps.products.migrations'},
        )
        self.migration_settings_override.enable()
        connections.databases[self.connection_alias] = {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': ':memory:',
            'OPTIONS': {},
            'TIME_ZONE': None,
            'USER': '',
            'PASSWORD': '',
            'HOST': '',
            'PORT': '',
            'AUTOCOMMIT': True,
            'ATOMIC_REQUESTS': False,
            'CONN_MAX_AGE': 0,
            'CONN_HEALTH_CHECKS': False,
            'TEST': {
                'CHARSET': None,
                'COLLATION': None,
                'MIGRATE': True,
                'MIRROR': None,
                'NAME': None,
            },
        }
        self.connection = connections[self.connection_alias]
        self.executor = MigrationExecutor(self.connection)
        self.executor.migrate([self.pre_payment_migration])
        self.pre_migration_apps = self.executor.loader.project_state(
            [self.pre_payment_migration],
        ).apps

    def tearDown(self):
        self.connection.close()
        connections.databases.pop(self.connection_alias, None)
        try:
            del connections[self.connection_alias]
        except AttributeError:
            pass
        self.migration_settings_override.disable()
        super().tearDown()

    def make_order(self, *, payment_status, reference=None, verified_at=None):
        UserModel = self.pre_migration_apps.get_model('accounts', 'User')
        OrderModel = self.pre_migration_apps.get_model('catalog', 'Order')
        user = UserModel.objects.using(self.connection.alias).create(
            username=f'migration-user-{OrderModel.objects.using(self.connection.alias).count()}',
            email=f'migration-user-{OrderModel.objects.using(self.connection.alias).count()}@example.com',
            password='!',
            role='customer',
        )
        now = timezone.now()
        return OrderModel.objects.using(self.connection.alias).create(
            customer_id=user.pk,
            customer_name_snapshot='Migration Customer',
            customer_mobile_snapshot='9876543210',
            delivery_address_line_1_snapshot='1 Migration Lane',
            delivery_address_line_2_snapshot='',
            delivery_city_snapshot='Kochi',
            delivery_state_snapshot='Kerala',
            delivery_postal_code_snapshot='682001',
            delivery_country_snapshot='India',
            status='confirmed' if payment_status in {'paid', 'refund_pending', 'partially_refunded', 'refunded'} else 'pending_payment',
            payment_method='razorpay',
            payment_status=payment_status,
            currency='INR',
            items_subtotal_inclusive=Decimal('100.00'),
            shipping_amount_inclusive=Decimal('0.00'),
            payable_total_inclusive=Decimal('100.00'),
            confirmed_at=now if payment_status in {'paid', 'refund_pending', 'partially_refunded', 'refunded'} else None,
            payment_verification_reference=reference,
            payment_verified_at=verified_at,
        )

    def test_actual_migration_preserves_attempt_status_and_is_irreversible(self):
        now = timezone.now()
        authorized_order = self.make_order(payment_status='authorized')
        failed_order = self.make_order(payment_status='failed')
        paid_order = self.make_order(
            payment_status='paid',
            reference='migration-paid-capture',
            verified_at=now,
        )

        self.executor = MigrationExecutor(self.connection)
        self.executor.migrate([self.payment_migration])
        migrated_apps = MigrationExecutor(self.connection).loader.project_state(
            [self.payment_migration],
        ).apps
        Attempt = migrated_apps.get_model('catalog', 'PaymentAttempt')
        Event = migrated_apps.get_model('catalog', 'PaymentEvent')
        self.assertEqual(
            Attempt.objects.using(self.connection.alias).get(order_id=authorized_order.pk).status,
            'authorized',
        )
        self.assertEqual(
            Attempt.objects.using(self.connection.alias).get(order_id=failed_order.pk).status,
            'failed',
        )
        self.assertEqual(
            Event.objects.using(self.connection.alias).get(order_id=paid_order.pk).provider_capture_id,
            'migration-paid-capture',
        )

        with self.assertRaises(IrreversibleError):
            MigrationExecutor(self.connection).migrate([self.pre_payment_migration])
        self.assertIn('catalog_paymentattempt', self.connection.introspection.table_names())
        self.assertEqual(
            Attempt.objects.using(self.connection.alias).filter(order_id=paid_order.pk).count(),
            1,
        )

    def test_actual_migration_rejects_invalid_legacy_records_before_schema_or_backfill(self):
        now = timezone.now()
        self.make_order(payment_status='paid', reference='', verified_at=now)
        self.make_order(payment_status='paid', reference='   ', verified_at=now)
        missing_timestamp_order = self.make_order(
            payment_status='paid',
            reference='migration-capture-missing-time',
            verified_at=now,
        )
        failed_order_with_reference = self.make_order(payment_status='failed')
        # This executor test always uses its private in-memory SQLite connection
        # (configured in setUp), so PRAGMA is deliberately limited to this test.
        with self.connection.cursor() as cursor:
            cursor.execute('PRAGMA ignore_check_constraints = ON')
            OrderModel = self.pre_migration_apps.get_model('catalog', 'Order')
            OrderModel.objects.using(self.connection.alias).filter(
                pk=missing_timestamp_order.pk,
            ).update(payment_verified_at=None)
            OrderModel.objects.using(self.connection.alias).filter(
                pk=failed_order_with_reference.pk,
            ).update(
                payment_verification_reference='unexpected-capture-for-failed-order',
                payment_verified_at=now,
            )
            cursor.execute('PRAGMA ignore_check_constraints = OFF')

        with self.assertRaisesRegex(RuntimeError, 'before creating payment tables or backfilling') as raised:
            MigrationExecutor(self.connection).migrate([self.payment_migration])
        self.assertIn(str(missing_timestamp_order.pk), str(raised.exception))
        self.assertIn(str(failed_order_with_reference.pk), str(raised.exception))
        self.assertNotIn('migration-capture-missing-time', str(raised.exception))
        tables = self.connection.introspection.table_names()
        self.assertNotIn('catalog_paymentattempt', tables)
        self.assertNotIn('catalog_paymentevent', tables)

    def test_commerce_configuration_migration_seeds_default_and_is_irreversible(self):
        self.executor = MigrationExecutor(self.connection)
        self.executor.migrate([self.commerce_configuration_migration])
        migrated_apps = MigrationExecutor(self.connection).loader.project_state(
            [self.commerce_configuration_migration],
        ).apps
        Configuration = migrated_apps.get_model('catalog', 'CommerceConfiguration')

        self.assertEqual(
            Configuration.objects.using(self.connection.alias).get(pk=1).shipping_amount_inclusive,
            Decimal('50.00'),
        )
        self.assertEqual(
            Configuration.objects.using(self.connection.alias).count(),
            1,
        )

        with self.assertRaises(IrreversibleError):
            MigrationExecutor(self.connection).migrate([self.payment_migration])
        self.assertIn(
            'catalog_commerceconfiguration',
            self.connection.introspection.table_names(),
        )
        self.assertEqual(
            Configuration.objects.using(self.connection.alias).get(pk=1).shipping_amount_inclusive,
            Decimal('50.00'),
        )

