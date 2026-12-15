from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User

from .models import CommerceConfiguration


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
