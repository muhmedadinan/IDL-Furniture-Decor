from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.test import TestCase
from rest_framework.test import APIClient

from apps.auth.models import User

from apps.products.models import CommerceConfiguration


class AdminCommerceConfigurationAPITests(TestCase):
    def setUp(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.admin = User.objects.create_user(
            username='shipping-admin',
            email='shipping-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        self.customer = User.objects.create_user(
            username='shipping-customer',
            email='shipping-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.url = reverse('admin-shipping-configuration')

    def test_admin_can_read_and_update_shipping_amount(self):
        retrieved = self.admin_client.get(self.url)
        updated = self.admin_client.patch(
            self.url,
            {'shipping_amount_inclusive': '125.40'},
            format='json',
        )

        self.assertEqual(retrieved.status_code, 200)
        self.assertEqual(
            retrieved.data['configuration']['shipping_amount_inclusive'],
            '50.00',
        )
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(
            updated.data['configuration']['shipping_amount_inclusive'],
            '125.40',
        )
        self.assertEqual(
            CommerceConfiguration.objects.get().shipping_amount_inclusive,
            Decimal('125.40'),
        )

    def test_customers_and_anonymous_users_cannot_read_or_update_configuration(self):
        for client in (self.customer_client, APIClient()):
            with self.subTest(client=client):
                self.assertIn(client.get(self.url).status_code, (401, 403))
                self.assertIn(
                    client.patch(
                        self.url,
                        {'shipping_amount_inclusive': '0.00'},
                        format='json',
                    ).status_code,
                    (401, 403),
                )
        self.assertEqual(
            CommerceConfiguration.objects.get().shipping_amount_inclusive,
            Decimal('50.00'),
        )

    def test_invalid_negative_precision_and_unknown_values_are_rejected(self):
        invalid_payloads = (
            {},
            {'shipping_amount_inclusive': '-0.01'},
            {'shipping_amount_inclusive': '12.345'},
            {'shipping_amount_inclusive': '100000000.00'},
            {'shipping_amount_inclusive': 'not-an-amount'},
            {'shipping_amount_inclusive': '1.00', 'payable_total': '0.00'},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.admin_client.patch(self.url, payload, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    CommerceConfiguration.objects.get().shipping_amount_inclusive,
                    Decimal('50.00'),
                )

    def test_database_rejects_a_second_configuration_row(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CommerceConfiguration._base_manager.bulk_create([
                    CommerceConfiguration(
                        pk=2,
                        shipping_amount_inclusive=Decimal('75.00'),
                    ),
                ])
        self.assertEqual(CommerceConfiguration.objects.count(), 1)


class CustomerShippingConfigurationAPITests(TestCase):
    def setUp(self):
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('50.00')},
        )
        self.admin = User.objects.create_user(
            username='customer-shipping-admin',
            email='customer-shipping-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        self.customer = User.objects.create_user(
            username='customer-shipping-reader',
            email='customer-shipping-reader@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.url = reverse('customer-shipping-configuration')

    def test_authenticated_customer_receives_only_shipping_charge(self):
        response = self.customer_client.get(self.url)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['shipping_charge'], '50.00')
        self.assertEqual(
            set(response.data),
            {'success', 'message', 'shipping_charge'},
        )

    def test_unauthenticated_request_is_rejected(self):
        response = APIClient().get(self.url)

        self.assertIn(response.status_code, (401, 403))

    def test_admin_role_cannot_use_customer_shipping_endpoint(self):
        response = self.admin_client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_customer_cannot_update_shipping_configuration(self):
        patch_response = self.customer_client.patch(
            self.url,
            {'shipping_charge': '0.00'},
            format='json',
        )
        post_response = self.customer_client.post(
            self.url,
            {'shipping_charge': '0.00'},
            format='json',
        )

        self.assertEqual(patch_response.status_code, 405)
        self.assertEqual(post_response.status_code, 405)
        self.assertEqual(
            CommerceConfiguration.objects.get().shipping_amount_inclusive,
            Decimal('50.00'),
        )

    def test_admin_changes_are_visible_on_the_next_customer_read(self):
        updated = self.admin_client.patch(
            reverse('admin-shipping-configuration'),
            {'shipping_amount_inclusive': '83.25'},
            format='json',
        )
        retrieved = self.customer_client.get(self.url)

        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(retrieved.status_code, 200, retrieved.data)
        self.assertEqual(retrieved.data['shipping_charge'], '83.25')

    def test_missing_configuration_returns_service_unavailable_without_default(self):
        CommerceConfiguration.objects.all().delete()

        response = self.customer_client.get(self.url)

        self.assertEqual(response.status_code, 503)
        self.assertNotIn('shipping_charge', response.data)
