from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
from shutil import rmtree
from tempfile import mkdtemp
from threading import Barrier

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.category.models import Category
from apps.invoices.services import get_or_issue_invoice_for_customer
from apps.orders.services import create_cod_order_with_items
from apps.orders.models import CommerceConfiguration
from apps.products.models import Product
from apps.settings.models import REQUIRED_INVOICE_SELLER_FIELDS, StoreConfiguration
from apps.settings.serializers import AdminStoreConfigurationSerializer


VALID_GSTIN = '29ABCDE1234F1Z5'


def _make_image_upload(name='logo.png', fmt='PNG', size=(64, 64), content_type='image/png'):
    buf = BytesIO()
    Image.new('RGB', size, color=(20, 20, 20)).save(buf, format=fmt)
    return SimpleUploadedFile(name, buf.getvalue(), content_type=content_type)


def _complete_store_payload(**overrides):
    data = {
        'store_name': 'IDL Furniture & Decor',
        'address_line_1': '100 Feet Road',
        'address_line_2': 'Indiranagar',
        'city': 'Bengaluru',
        'state': 'Karnataka',
        'postal_code': '560038',
        'country': 'India',
        'phone': '9876543210',
        'email': 'billing@idlfurniture.example',
        'gstin': VALID_GSTIN,
        'invoice_prefix': 'IDL',
    }
    data.update(overrides)
    return data


def _temp_media_settings(media_root):
    return {
        'MEDIA_ROOT': media_root,
        'STORAGES': {
            'default': {
                'BACKEND': 'django.core.files.storage.FileSystemStorage',
            },
            'staticfiles': {
                'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
            },
        },
    }


class StoreConfigurationAPITests(TestCase):
    def setUp(self):
        self.media_root = mkdtemp(prefix='idl-settings-test-')
        self.settings_override = override_settings(**_temp_media_settings(self.media_root))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.addCleanup(lambda: rmtree(self.media_root, ignore_errors=True))

        self.admin = User.objects.create_user(
            username='settings-admin',
            email='settings-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        self.customer = User.objects.create_user(
            username='settings-customer',
            email='settings-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.client = APIClient()
        self.url = reverse('admin-store-configuration')

    def test_unauthenticated_and_customer_access_denied(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.patch(self.url, {'store_name': 'X'}).status_code, 401)

        self.client.force_authenticate(self.customer)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.patch(self.url, {'store_name': 'X'}).status_code, 403)

    def test_admin_get_does_not_create_row_and_reports_missing_fields(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(StoreConfiguration.objects.exists())
        config = response.data['configuration']
        self.assertFalse(config['invoice_ready'])
        self.assertEqual(
            set(config['missing_invoice_fields']),
            set(REQUIRED_INVOICE_SELLER_FIELDS) - {'country'},
        )

        blank_country = self.client.patch(self.url, {'country': ''}, format='json')
        self.assertEqual(blank_country.status_code, 200, blank_country.data)
        self.assertFalse(blank_country.data['configuration']['invoice_ready'])
        self.assertIn('country', blank_country.data['configuration']['missing_invoice_fields'])

    def test_admin_patch_saves_valid_details_and_marks_invoice_ready(self):
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            self.url,
            _complete_store_payload(gstin=VALID_GSTIN.lower(), invoice_prefix='idl/inv'),
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        config = response.data['configuration']
        self.assertTrue(config['invoice_ready'])
        self.assertEqual(config['missing_invoice_fields'], [])
        self.assertEqual(config['gstin'], VALID_GSTIN)
        self.assertEqual(config['invoice_prefix'], 'IDL/INV')
        self.assertEqual(StoreConfiguration.objects.count(), 1)
        self.assertEqual(StoreConfiguration.objects.get().pk, StoreConfiguration.SINGLETON_PK)

    def test_singleton_model_forces_pk_one_and_rejects_second_row_constraint(self):
        first = StoreConfiguration.objects.create(**_complete_store_payload())
        self.assertEqual(first.pk, StoreConfiguration.SINGLETON_PK)

        # Model save() forces pk=1 and runs full_clean(), rejecting a second instance.
        second = StoreConfiguration(id=2, store_name='Second')
        with self.assertRaises(ValidationError) as exc_info:
            second.save()
        self.assertIn('id', exc_info.exception.message_dict)

        # Database CheckConstraint(id=1) independently rejects direct pk=2 insertion.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StoreConfiguration.objects.bulk_create([
                    StoreConfiguration(id=2, store_name='Invalid Second'),
                ])

        # Updating the existing singleton row still works.
        first.store_name = 'Updated Store Name'
        first.save()
        self.assertEqual(StoreConfiguration.objects.count(), 1)
        self.assertEqual(StoreConfiguration.objects.get().store_name, 'Updated Store Name')

    def test_gstin_and_invoice_prefix_validation(self):
        self.client.force_authenticate(self.admin)
        bad_gstin = self.client.patch(self.url, {'gstin': 'INVALID-GST'}, format='json')
        self.assertEqual(bad_gstin.status_code, 400)
        self.assertIn('gstin', bad_gstin.data['errors'])

        bad_prefix = self.client.patch(self.url, {'invoice_prefix': 'inv bad!'}, format='json')
        self.assertEqual(bad_prefix.status_code, 400)
        self.assertIn('invoice_prefix', bad_prefix.data['errors'])

        with self.assertRaises(ValidationError):
            StoreConfiguration(gstin='12345').full_clean()

    def test_state_normalization_validation_and_gstin_cross_check(self):
        self.client.force_authenticate(self.admin)

        # Invalid/misspelled state is rejected.
        bad_state = self.client.patch(self.url, {'state': 'Karnadaka'}, format='json')
        self.assertEqual(bad_state.status_code, 400)
        self.assertIn('state', bad_state.data['errors'])

        # Incremental setup with state only (blank GSTIN) is allowed, not ready.
        state_only = self.client.patch(self.url, {'state': '  karnataka '}, format='json')
        self.assertEqual(state_only.status_code, 200, state_only.data)
        self.assertEqual(state_only.data['configuration']['state'], 'Karnataka')
        self.assertFalse(state_only.data['configuration']['invoice_ready'])

        # Full PATCH with mismatched GSTIN and state is rejected.
        full_mismatch = self.client.patch(
            self.url,
            {'state': 'Kerala', 'gstin': VALID_GSTIN},
            format='json',
        )
        self.assertEqual(full_mismatch.status_code, 400)
        self.assertIn('gstin', full_mismatch.data['errors'])

        # Save valid Karnataka + 29... configuration.
        valid = self.client.patch(self.url, _complete_store_payload(), format='json')
        self.assertEqual(valid.status_code, 200, valid.data)
        self.assertTrue(valid.data['configuration']['invoice_ready'])

        # Partial PATCH changing ONLY GSTIN to Kerala code (32) against Karnataka is rejected.
        gstin_only_mismatch = self.client.patch(
            self.url,
            {'gstin': '32ABCDE1234F1Z5'},
            format='json',
        )
        self.assertEqual(gstin_only_mismatch.status_code, 400)
        self.assertIn('gstin', gstin_only_mismatch.data['errors'])

        # Partial PATCH changing ONLY state to Kerala against existing 29... GSTIN is rejected.
        state_only_mismatch = self.client.patch(
            self.url,
            {'state': 'Kerala'},
            format='json',
        )
        self.assertEqual(state_only_mismatch.status_code, 400)
        self.assertIn('gstin', state_only_mismatch.data['errors'])
        config = StoreConfiguration.objects.get()
        self.assertEqual(config.state, 'Karnataka')
        self.assertEqual(config.gstin, VALID_GSTIN)

        # Direct serializer partial validation with instance also rejects mismatch.
        serializer = AdminStoreConfigurationSerializer(
            instance=config,
            data={'state': 'Kerala'},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('gstin', serializer.errors)

        # Incremental setup with GSTIN only (blank state) is allowed, not ready.
        StoreConfiguration.objects.all().delete()
        gstin_only = self.client.patch(
            self.url,
            {'gstin': '32ABCDE1234F1Z5'},
            format='json',
        )
        self.assertEqual(gstin_only.status_code, 200, gstin_only.data)
        self.assertEqual(gstin_only.data['configuration']['state'], '')
        self.assertFalse(gstin_only.data['configuration']['invoice_ready'])

    def test_logo_validation_rejects_bad_type_extension_mismatch_size_and_dimensions(self):
        self.client.force_authenticate(self.admin)

        gif = _make_image_upload(name='logo.gif', fmt='GIF', content_type='image/gif')
        self.assertEqual(self.client.patch(self.url, {'store_logo': gif}, format='multipart').status_code, 400)

        mismatch = _make_image_upload(name='logo.jpg', fmt='PNG', content_type='image/jpeg')
        self.assertEqual(self.client.patch(self.url, {'store_logo': mismatch}, format='multipart').status_code, 400)

        tiny = _make_image_upload(name='tiny.png', fmt='PNG', size=(8, 8))
        self.assertEqual(self.client.patch(self.url, {'store_logo': tiny}, format='multipart').status_code, 400)

        oversized = SimpleUploadedFile('big.png', b'x' * (2 * 1024 * 1024 + 1), content_type='image/png')
        self.assertEqual(self.client.patch(self.url, {'store_logo': oversized}, format='multipart').status_code, 400)

    def test_logo_upload_replacement_clear_and_failed_update_preserves_old_logo(self):
        self.client.force_authenticate(self.admin)

        with self.captureOnCommitCallbacks(execute=True):
            upload = self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('first.png')},
                format='multipart',
            )
        self.assertEqual(upload.status_code, 200, upload.data)
        config = StoreConfiguration.objects.get()
        storage = config.store_logo.storage
        first_name = config.store_logo.name
        self.assertTrue(storage.exists(first_name))

        # Validation failure alongside clear_logo must preserve the existing logo file.
        with self.captureOnCommitCallbacks(execute=True):
            failed = self.client.patch(
                self.url,
                {'clear_logo': 'true', 'gstin': 'BAD'},
                format='multipart',
            )
        self.assertEqual(failed.status_code, 400)
        config.refresh_from_db()
        self.assertEqual(config.store_logo.name, first_name)
        self.assertTrue(storage.exists(first_name))

        # Replacement deletes the unreferenced previous logo after commit.
        with self.captureOnCommitCallbacks(execute=True):
            replaced = self.client.patch(
                self.url,
                {'store_logo': _make_image_upload('second.png')},
                format='multipart',
            )
        self.assertEqual(replaced.status_code, 200, replaced.data)
        config.refresh_from_db()
        second_name = config.store_logo.name
        self.assertNotEqual(second_name, first_name)
        self.assertTrue(storage.exists(second_name))
        self.assertFalse(storage.exists(first_name))

        # Explicit clear removes unreferenced logo after commit.
        with self.captureOnCommitCallbacks(execute=True):
            cleared = self.client.patch(self.url, {'clear_logo': 'true'}, format='multipart')
        self.assertEqual(cleared.status_code, 200, cleared.data)
        config.refresh_from_db()
        self.assertFalse(config.store_logo)
        self.assertFalse(storage.exists(second_name))

    def test_logo_referenced_by_issued_invoice_is_not_deleted_on_replace(self):
        self.client.force_authenticate(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            upload = self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('archived.png')},
                format='multipart',
            )
        self.assertEqual(upload.status_code, 200, upload.data)
        config = StoreConfiguration.objects.get()
        storage = config.store_logo.storage
        archived_name = config.store_logo.name

        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        category = Category.objects.create(name='Logo Retention Category')
        product = Product.objects.create(
            name='Logo Retention Chair',
            price=Decimal('1000.00'),
            category=category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        address = Address.objects.create(
            user=self.customer,
            full_name='Logo Buyer',
            phone_number='9876543210',
            address_line_1='10 Archive Street',
            city='Bengaluru',
            state='Karnataka',
            postal_code='560001',
            country='India',
        )
        order = create_cod_order_with_items(
            customer=self.customer,
            delivery_address=address,
            items=[{'product': product, 'quantity': 1}],
            shipping_amount_inclusive=Decimal('100.00'),
        )
        invoice = get_or_issue_invoice_for_customer(order_id=order.pk, customer=self.customer)
        self.assertIsNotNone(invoice)
        self.assertEqual(invoice.seller_snapshot['store_logo_name'], archived_name)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.patch(
                self.url,
                {'store_logo': _make_image_upload('newer.png')},
                format='multipart',
            )
        self.assertEqual(response.status_code, 200, response.data)
        config.refresh_from_db()
        self.assertNotEqual(config.store_logo.name, archived_name)
        self.assertTrue(storage.exists(config.store_logo.name))
        self.assertTrue(storage.exists(archived_name))


class StoreConfigurationConcurrencyTests(TransactionTestCase):
    """PostgreSQL-only concurrency verification for singleton creation."""

    def test_concurrent_first_patch_keeps_single_row(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires PostgreSQL row locking semantics.')

        admin = User.objects.create_user(
            username='conc-settings-admin',
            email='conc-settings-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        barrier = Barrier(2)
        url = reverse('admin-store-configuration')

        def worker(name):
            close_old_connections()
            client = APIClient()
            client.force_authenticate(admin)
            barrier.wait(timeout=5)
            try:
                response = client.patch(url, {'store_name': name}, format='json')
                return response.status_code, response.data
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, ['First Name', 'Second Name']))

        self.assertEqual([code for code, _ in results], [200, 200], results)
        self.assertEqual(StoreConfiguration.objects.count(), 1)
        self.assertIn(StoreConfiguration.objects.get().store_name, {'First Name', 'Second Name'})
