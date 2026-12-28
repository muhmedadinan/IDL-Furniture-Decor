from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
from io import BytesIO
import os
import re
from shutil import rmtree
from tempfile import mkdtemp
from threading import Barrier
from unittest.mock import patch

from cloudinary.exceptions import NotFound
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, IntegrityError, close_old_connections, connection, transaction
from django.db.models import QuerySet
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
from common.storage import CloudinaryImageStorage, CloudinaryStorageError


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

        # Clearing store logo must also preserve archived invoice snapshot asset.
        newer_name = config.store_logo.name
        with self.captureOnCommitCallbacks(execute=True):
            cleared = self.client.patch(self.url, {'clear_logo': 'true'}, format='multipart')
        self.assertEqual(cleared.status_code, 200, cleared.data)
        config.refresh_from_db()
        self.assertFalse(config.store_logo)
        self.assertFalse(storage.exists(newer_name))
        self.assertTrue(storage.exists(archived_name))

    def test_logo_validation_rejects_animated_strips_exif_preserves_alpha_and_uses_uuid(self):
        self.client.force_authenticate(self.admin)

        # Animated WebP (2 frames) must be rejected.
        f1 = Image.new('RGB', (32, 32), color=(255, 0, 0))
        f2 = Image.new('RGB', (32, 32), color=(0, 0, 255))
        anim_buf = BytesIO()
        f1.save(anim_buf, format='WEBP', save_all=True, append_images=[f2], duration=100, loop=0)
        anim_upload = SimpleUploadedFile('anim.webp', anim_buf.getvalue(), content_type='image/webp')
        anim_res = self.client.patch(self.url, {'store_logo': anim_upload}, format='multipart')
        self.assertEqual(anim_res.status_code, 400)
        self.assertIn('store_logo', anim_res.data['errors'])

        # JPEG with EXIF metadata must be stripped and stored under a UUID name.
        exif = Image.Exif()
        exif[315] = 'Sensitive Artist Name'  # Artist tag
        exif[274] = 1  # Orientation
        jpg_buf = BytesIO()
        Image.new('RGB', (48, 32), color=(10, 80, 120)).save(jpg_buf, format='JPEG', exif=exif.tobytes())
        jpg_upload = SimpleUploadedFile('secret-client-logo.jpg', jpg_buf.getvalue(), content_type='image/jpeg')
        with self.captureOnCommitCallbacks(execute=True):
            jpg_res = self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': jpg_upload},
                format='multipart',
            )
        self.assertEqual(jpg_res.status_code, 200, jpg_res.data)
        config = StoreConfiguration.objects.get()
        self.assertRegex(config.store_logo.name, r'^store/logo_[0-9a-f]{32}\.jpg$')
        self.assertNotIn('secret-client-logo', config.store_logo.name)
        with config.store_logo.storage.open(config.store_logo.name, 'rb') as fh:
            saved_jpg = Image.open(fh)
            saved_exif = saved_jpg.getexif()
            self.assertEqual(len(saved_exif), 0)

        # PNG with RGBA transparency must preserve alpha channel and UUID filename.
        alpha_img = Image.new('RGBA', (32, 32), color=(20, 140, 200, 0))
        alpha_img.putpixel((10, 10), (20, 140, 200, 255))
        png_buf = BytesIO()
        alpha_img.save(png_buf, format='PNG')
        png_upload = SimpleUploadedFile('transparent-brand.png', png_buf.getvalue(), content_type='image/png')
        with self.captureOnCommitCallbacks(execute=True):
            png_res = self.client.patch(
                self.url,
                {'store_logo': png_upload},
                format='multipart',
            )
        self.assertEqual(png_res.status_code, 200, png_res.data)
        config.refresh_from_db()
        self.assertRegex(config.store_logo.name, r'^store/logo_[0-9a-f]{32}\.png$')
        with config.store_logo.storage.open(config.store_logo.name, 'rb') as fh:
            saved_png = Image.open(fh)
            self.assertEqual(saved_png.mode, 'RGBA')
            self.assertEqual(saved_png.getpixel((0, 0))[3], 0)
            self.assertEqual(saved_png.getpixel((10, 10))[3], 255)

    def test_direct_serializer_update_remains_compatible_and_clear_precedence(self):
        config = StoreConfiguration.objects.create(pk=StoreConfiguration.SINGLETON_PK, **_complete_store_payload())
        serializer = AdminStoreConfigurationSerializer(
            config,
            data={'store_logo': _make_image_upload('direct.png')},
            partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        with self.captureOnCommitCallbacks(execute=True):
            updated = serializer.update(config, serializer.validated_data)
        storage = updated.store_logo.storage
        first_name = updated.store_logo.name
        self.assertRegex(first_name, r'^store/logo_[0-9a-f]{32}\.png$')
        self.assertTrue(storage.exists(first_name))

        # Sending both clear_logo=True and a new store_logo replaces instead of clearing.
        replace_serializer = AdminStoreConfigurationSerializer(
            updated,
            data={'clear_logo': True, 'store_logo': _make_image_upload('wins.png')},
            partial=True,
        )
        self.assertTrue(replace_serializer.is_valid(), replace_serializer.errors)
        with self.captureOnCommitCallbacks(execute=True):
            replaced = replace_serializer.update(updated, replace_serializer.validated_data)
        self.assertTrue(replaced.store_logo)
        self.assertNotEqual(replaced.store_logo.name, first_name)
        self.assertFalse(storage.exists(first_name))

        # Explicit store_logo=None clears the logo and removes the unreferenced file.
        second_name = replaced.store_logo.name
        null_serializer = AdminStoreConfigurationSerializer(
            replaced,
            data={'store_logo': None},
            partial=True,
        )
        self.assertTrue(null_serializer.is_valid(), null_serializer.errors)
        with self.captureOnCommitCallbacks(execute=True):
            cleared = null_serializer.update(replaced, null_serializer.validated_data)
        self.assertFalse(cleared.store_logo)
        self.assertFalse(storage.exists(second_name))


class StoreLogoCloudinaryLifecycleTests(TestCase):
    def setUp(self):
        self.env_patcher = patch.dict(os.environ, {
            'CLOUDINARY_CLOUD_NAME': 'test-cloud',
            'CLOUDINARY_API_KEY': 'test-key',
            'CLOUDINARY_API_SECRET': 'test-secret',
        })
        self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)

        self.remote_assets = {}
        resource_patcher = patch(
            'common.storage.cloudinary.api.resource',
            side_effect=self._get_remote_asset,
        )
        upload_patcher = patch(
            'common.storage.cloudinary.uploader.upload',
            side_effect=self._upload_remote_asset,
        )
        destroy_patcher = patch(
            'common.storage.cloudinary.uploader.destroy',
            side_effect=self._delete_remote_asset,
        )
        self.resource_mock = resource_patcher.start()
        self.upload_mock = upload_patcher.start()
        self.destroy_mock = destroy_patcher.start()
        self.addCleanup(resource_patcher.stop)
        self.addCleanup(upload_patcher.stop)
        self.addCleanup(destroy_patcher.stop)

        self.admin = User.objects.create_user(
            username='cloud-settings-admin',
            email='cloud-settings-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        self.customer = User.objects.create_user(
            username='cloud-settings-customer',
            email='cloud-settings-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.url = reverse('admin-store-configuration')

    def _get_remote_asset(self, public_id, **kwargs):
        if public_id not in self.remote_assets:
            raise NotFound('not found')
        return {'public_id': public_id, 'resource_type': 'image', 'bytes': 1}

    def _upload_remote_asset(self, file, folder, public_id, **kwargs):
        full_id = f'{folder}/{public_id}'
        self.remote_assets[full_id] = True
        return {
            'public_id': full_id,
            'resource_type': 'image',
            'secure_url': 'https://res.cloudinary.com/test-cloud/image/upload/test.png',
        }

    def _delete_remote_asset(self, public_id, **kwargs):
        self.remote_assets.pop(public_id, None)
        return {'result': 'ok'}

    def _issue_invoice_for_current_logo(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        category = Category.objects.create(name='Cloud Logo Invoice Category')
        product = Product.objects.create(
            name='Cloud Logo Chair',
            price=Decimal('1000.00'),
            category=category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        address = Address.objects.create(
            user=self.customer,
            full_name='Cloud Logo Buyer',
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
        return get_or_issue_invoice_for_customer(order_id=order.pk, customer=self.customer)

    def test_no_double_upload_with_pre_uploaded_logo(self):
        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('one.png')},
                format='multipart',
            )
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(self.upload_mock.call_count, 1)

        with self.captureOnCommitCallbacks(execute=True):
            second = self.client.patch(
                self.url,
                {'store_logo': _make_image_upload('two.png')},
                format='multipart',
            )
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(self.upload_mock.call_count, 2)

    def test_db_failure_cleans_only_new_logo_and_preserves_old(self):
        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('old.png')},
                format='multipart',
            )
        self.assertEqual(first.status_code, 200, first.data)
        config = StoreConfiguration.objects.get()
        old_name = config.store_logo.name
        old_public_id = CloudinaryImageStorage()._asset(old_name)[3]

        uploaded_ids = []
        orig_upload = self._upload_remote_asset

        def track_upload(file, folder, public_id, **kwargs):
            result = orig_upload(file, folder, public_id, **kwargs)
            uploaded_ids.append(result['public_id'])
            return result

        self.upload_mock.side_effect = track_upload
        with (
            patch.object(StoreConfiguration, 'save', side_effect=DatabaseError('db-secret')),
            self.captureOnCommitCallbacks(execute=True),
        ):
            with self.assertRaisesMessage(DatabaseError, 'db-secret'):
                self.client.patch(
                    self.url,
                    {'store_logo': _make_image_upload('new.png')},
                    format='multipart',
                )

        self.assertEqual(len(uploaded_ids), 1)
        new_public_id = uploaded_ids[0]
        config.refresh_from_db()
        self.assertEqual(config.store_logo.name, old_name)
        self.assertIn(old_public_id, self.remote_assets)
        self.assertNotIn(new_public_id, self.remote_assets)
        self.destroy_mock.assert_called_once()
        self.assertEqual(self.destroy_mock.call_args.args[0], new_public_id)

    def test_rollback_cleanup_skips_invoice_referenced_and_reused_assets(self):
        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('archived.png')},
                format='multipart',
            )
        self.assertEqual(first.status_code, 200, first.data)
        config = StoreConfiguration.objects.get()
        archived_name = config.store_logo.name
        archived_public_id = CloudinaryImageStorage()._asset(archived_name)[3]
        invoice = self._issue_invoice_for_current_logo()
        self.assertEqual(invoice.seller_snapshot['store_logo_name'], archived_name)

        # Reused current asset must not be deleted on success or DB failure.
        with (
            patch.object(CloudinaryImageStorage, 'save', return_value=archived_name),
            self.captureOnCommitCallbacks(execute=True),
        ):
            ok_res = self.client.patch(
                self.url,
                {'store_logo': _make_image_upload('same.png')},
                format='multipart',
            )
        self.assertEqual(ok_res.status_code, 200, ok_res.data)
        self.destroy_mock.assert_not_called()

        with (
            patch.object(CloudinaryImageStorage, 'save', return_value=archived_name),
            patch.object(StoreConfiguration, 'save', side_effect=DatabaseError('db-fail')),
        ):
            with self.assertRaisesMessage(DatabaseError, 'db-fail'):
                self.client.patch(
                    self.url,
                    {'store_logo': _make_image_upload('same-fail.png')},
                    format='multipart',
                )
        self.assertIn(archived_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()

        # Replace with a newer logo so archived_name is only in OrderInvoice.seller_snapshot.
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(self.url, {'store_logo': _make_image_upload('newer.png')}, format='multipart')
        self.assertIn(archived_public_id, self.remote_assets)
        self.destroy_mock.reset_mock()

        # Rollback cleanup must skip archived_name because OrderInvoice references it.
        with (
            patch.object(CloudinaryImageStorage, 'save', return_value=archived_name),
            patch.object(StoreConfiguration, 'save', side_effect=DatabaseError('db-fail-inv')),
        ):
            with self.assertRaisesMessage(DatabaseError, 'db-fail-inv'):
                self.client.patch(
                    self.url,
                    {'store_logo': _make_image_upload('reupload-archived.png')},
                    format='multipart',
                )
        self.assertIn(archived_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()

    def test_rollback_and_on_commit_reference_check_failures_fail_closed(self):
        uploaded_names = []
        original_save = CloudinaryImageStorage.save
        original_exists = QuerySet.exists

        def track_save(storage_self, name, content):
            saved = original_save(storage_self, name, content)
            uploaded_names.append(saved)
            return saved

        def fail_logo_exists(qs_self):
            sql = str(qs_self.query)
            if 'store_logo' in sql:
                raise DatabaseError('ref-check-secret')
            return original_exists(qs_self)

        with (
            patch.object(CloudinaryImageStorage, 'save', autospec=True, side_effect=track_save),
            patch.object(StoreConfiguration, 'save', side_effect=DatabaseError('orig-db-error')),
            patch.object(QuerySet, 'exists', autospec=True, side_effect=fail_logo_exists),
            self.assertLogs('apps.settings.serializers', level='WARNING') as rb_logs,
        ):
            with self.assertRaisesMessage(DatabaseError, 'orig-db-error'):
                self.client.patch(
                    self.url,
                    {**_complete_store_payload(), 'store_logo': _make_image_upload('rb.png')},
                    format='multipart',
                )

        rb_label = hashlib.sha256(uploaded_names[0].encode('utf-8')).hexdigest()[:12]
        rb_combined = ' '.join(rb_logs.output)
        self.destroy_mock.assert_not_called()
        self.assertIn(rb_label, rb_combined)
        self.assertIn('DatabaseError', rb_combined)
        self.assertNotIn('ref-check-secret', rb_combined)
        self.assertNotIn(uploaded_names[0], rb_combined)

        # Now test on_commit reference-check failure.
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('first-oc.png')},
                format='multipart',
            )
        config = StoreConfiguration.objects.get()
        first_name = config.store_logo.name
        first_public_id = CloudinaryImageStorage()._asset(first_name)[3]
        oc_label = hashlib.sha256(first_name.encode('utf-8')).hexdigest()[:12]

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            res = self.client.patch(
                self.url,
                {'store_logo': _make_image_upload('second-oc.png')},
                format='multipart',
            )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(len(callbacks), 1)
        with (
            patch.object(QuerySet, 'exists', side_effect=DatabaseError('oc-ref-secret')),
            self.assertLogs('apps.settings.serializers', level='WARNING') as oc_logs,
        ):
            callbacks[0]()

        oc_combined = ' '.join(oc_logs.output)
        self.assertIn(first_public_id, self.remote_assets)
        self.destroy_mock.assert_not_called()
        self.assertIn(oc_label, oc_combined)
        self.assertIn('DatabaseError', oc_combined)
        self.assertNotIn('oc-ref-secret', oc_combined)
        self.assertNotIn(first_public_id, oc_combined)
        self.assertNotIn(first_name, oc_combined)

    def test_on_commit_delete_errors_preserve_200_and_log_sanitized(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('a.png')},
                format='multipart',
            )
        config = StoreConfiguration.objects.get()
        name_a = config.store_logo.name
        label_a = hashlib.sha256(name_a.encode('utf-8')).hexdigest()[:12]

        with (
            patch.object(
                CloudinaryImageStorage,
                'delete',
                side_effect=CloudinaryStorageError('raw-cloud-secret'),
            ),
            self.assertLogs('apps.settings.serializers', level='WARNING') as logs_a,
            self.captureOnCommitCallbacks(execute=True),
        ):
            res_b = self.client.patch(
                self.url,
                {'store_logo': _make_image_upload('b.png')},
                format='multipart',
            )
        self.assertEqual(res_b.status_code, 200, res_b.data)
        combined_a = ' '.join(logs_a.output)
        self.assertIn(label_a, combined_a)
        self.assertIn('CloudinaryStorageError', combined_a)
        self.assertNotIn('raw-cloud-secret', combined_a)
        self.assertNotIn(name_a, combined_a)

        config.refresh_from_db()
        name_b = config.store_logo.name
        label_b = hashlib.sha256(name_b.encode('utf-8')).hexdigest()[:12]

        with (
            patch.object(
                CloudinaryImageStorage,
                'delete',
                side_effect=RuntimeError('unexpected-secret'),
            ),
            self.assertLogs('apps.settings.serializers', level='WARNING') as logs_b,
            self.captureOnCommitCallbacks(execute=True),
        ):
            res_clear = self.client.patch(
                self.url,
                {'clear_logo': 'true'},
                format='multipart',
            )
        self.assertEqual(res_clear.status_code, 200, res_clear.data)
        combined_b = ' '.join(logs_b.output)
        self.assertIn(label_b, combined_b)
        self.assertIn('RuntimeError', combined_b)
        self.assertNotIn('unexpected-secret', combined_b)
        self.assertNotIn(name_b, combined_b)


class StoreLogoTransactionLifecycleTests(TransactionTestCase):
    def setUp(self):
        self.media_root = mkdtemp(prefix='idl-settings-tx-test-')
        self.settings_override = override_settings(**_temp_media_settings(self.media_root))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.addCleanup(lambda: rmtree(self.media_root, ignore_errors=True))

        self.admin = User.objects.create_user(
            username='tx-settings-admin',
            email='tx-settings-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.url = reverse('admin-store-configuration')

    def test_upload_runs_outside_atomic_block_and_uses_latest_locked_logo(self):
        storage = StoreConfiguration._meta.get_field('store_logo').storage
        original_save = FileSystemStorage.save
        atomic_states = []

        def inspect_save(storage_self, name, content):
            atomic_states.append(connection.in_atomic_block)
            return original_save(storage_self, name, content)

        with patch.object(FileSystemStorage, 'save', autospec=True, side_effect=inspect_save):
            first = self.client.patch(
                self.url,
                {**_complete_store_payload(), 'store_logo': _make_image_upload('first.png')},
                format='multipart',
            )
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(atomic_states, [False])
        config = StoreConfiguration.objects.get()
        stale_name = config.store_logo.name

        # Simulate a concurrent logo update committed before the lock is acquired.
        interleaved_name = storage.save(
            'store/logo_interleaved_latest.png',
            _make_image_upload('interleaved.png'),
        )
        atomic_states.clear()

        def simulate_concurrent_replace(storage_self, name, content):
            atomic_states.append(connection.in_atomic_block)
            StoreConfiguration.objects.filter(pk=StoreConfiguration.SINGLETON_PK).update(
                store_logo=interleaved_name,
            )
            return original_save(storage_self, name, content)

        with patch.object(FileSystemStorage, 'save', autospec=True, side_effect=simulate_concurrent_replace):
            latest = self.client.patch(
                self.url,
                {'store_logo': _make_image_upload('latest.png')},
                format='multipart',
            )

        self.assertEqual(latest.status_code, 200, latest.data)
        self.assertEqual(atomic_states, [False])
        config.refresh_from_db()
        latest_name = config.store_logo.name
        self.assertNotEqual(latest_name, interleaved_name)
        self.assertTrue(storage.exists(latest_name))
        # Locked read must clean up the latest committed logo, not the stale one.
        self.assertFalse(storage.exists(interleaved_name))
        self.assertTrue(storage.exists(stale_name))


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
