from django.test import TestCase
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User


class AddressAPITests(TestCase):
    list_url = '/api/accounts/addresses/'

    def setUp(self):
        self.customer = User.objects.create_user(
            username='address-customer',
            email='address-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
            is_active=True,
        )
        self.other_customer = User.objects.create_user(
            username='other-address-customer',
            email='other-address-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
            is_active=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.customer)
        self.other_client = APIClient()
        self.other_client.force_authenticate(user=self.other_customer)

    @staticmethod
    def address_data(name, line, city):
        return {
            'full_name': name,
            'phone_number': '5551234567',
            'address_type': 'home',
            'address_line_1': line,
            'address_line_2': '',
            'city': city,
            'state': 'Kerala',
            'postal_code': '682001',
            'country': 'India',
        }

    def create_address(self, client, name, line, city):
        return client.post(
            self.list_url,
            self.address_data(name, line, city),
            format='json',
        )

    def test_first_address_is_default_and_list_response_is_compatible(self):
        first = self.create_address(
            self.client,
            'First Recipient',
            '1 First Road',
            'Kochi',
        )
        second = self.create_address(
            self.client,
            'Second Recipient',
            '2 Second Road',
            'Kochi',
        )

        self.assertEqual(first.status_code, 201)
        self.assertTrue(first.data['address']['is_default'])
        self.assertEqual(second.status_code, 201)
        self.assertFalse(second.data['address']['is_default'])

        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['total_addresses'], 2)
        self.assertEqual(
            [item['id'] for item in response.data['addresses']],
            [first.data['address']['id'], second.data['address']['id']],
        )

    def test_address_crud_default_changes_and_default_reassignment(self):
        first = self.create_address(
            self.client,
            'First Recipient',
            '1 First Road',
            'Kochi',
        )
        second = self.create_address(
            self.client,
            'Second Recipient',
            '2 Second Road',
            'Kochi',
        )
        newest = self.create_address(
            self.client,
            'Newest Recipient',
            '3 Newest Road',
            'Thrissur',
        )
        first_id = first.data['address']['id']
        second_id = second.data['address']['id']
        newest_id = newest.data['address']['id']

        set_default = self.client.patch(
            f'{self.list_url}{second_id}/set-default/',
            {},
            format='json',
        )
        self.assertEqual(set_default.status_code, 200)
        self.assertTrue(set_default.data['success'])

        listing = self.client.get(self.list_url)
        defaults = {
            item['id']: item['is_default']
            for item in listing.data['addresses']
        }
        self.assertTrue(defaults[second_id])
        self.assertFalse(defaults[first_id])
        self.assertFalse(defaults[newest_id])

        update = self.client.patch(
            f'{self.list_url}{newest_id}/',
            {'city': 'Calicut'},
            format='json',
        )
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.data['address']['city'], 'Calicut')

        delete_default = self.client.delete(f'{self.list_url}{second_id}/')
        self.assertEqual(delete_default.status_code, 200)
        remaining = self.client.get(self.list_url)
        defaults = {
            item['id']: item['is_default']
            for item in remaining.data['addresses']
        }
        self.assertTrue(defaults[newest_id])
        self.assertFalse(defaults[first_id])

        delete_non_default = self.client.delete(f'{self.list_url}{first_id}/')
        self.assertEqual(delete_non_default.status_code, 200)

    def test_customer_cannot_access_another_customers_address(self):
        created = self.create_address(
            self.other_client,
            'Other Recipient',
            '9 Other Road',
            'Kochi',
        )
        address_id = created.data['address']['id']

        for response in (
            self.client.patch(
                f'{self.list_url}{address_id}/',
                {'city': 'Unauthorized'},
                format='json',
            ),
            self.client.delete(f'{self.list_url}{address_id}/'),
            self.client.patch(
                f'{self.list_url}{address_id}/set-default/',
                {},
                format='json',
            ),
        ):
            self.assertEqual(response.status_code, 404)

        self.assertEqual(self.client.get(self.list_url).data['total_addresses'], 0)

    def test_unauthenticated_address_requests_are_denied(self):
        anonymous = APIClient()
        get_response = anonymous.get(self.list_url)
        post_response = anonymous.post(
            self.list_url,
            self.address_data('Anonymous', '1 Nowhere Road', 'Kochi'),
            format='json',
        )

        self.assertEqual(get_response.status_code, 401)
        self.assertEqual(post_response.status_code, 401)

    def test_state_normalization_validation_and_legacy_readability(self):
        payload = self.address_data('State Buyer', '10 State Street', 'Bengaluru')
        payload['state'] = '  karnataka '
        created = self.client.post(self.list_url, payload, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['address']['state'], 'Karnataka')
        address_id = created.data['address']['id']

        bad_create = self.address_data('Bad State', '11 State Street', 'Bengaluru')
        bad_create['state'] = 'Karnadaka'
        create_resp = self.client.post(self.list_url, bad_create, format='json')
        self.assertEqual(create_resp.status_code, 400)
        self.assertIn('state', create_resp.data['errors'])

        bad_patch = self.client.patch(
            f'{self.list_url}{address_id}/',
            {'state': 'Aandra Pradesh'},
            format='json',
        )
        self.assertEqual(bad_patch.status_code, 400)
        self.assertIn('state', bad_patch.data['errors'])

        # Existing misspelled DB record stays readable via GET without modifying it.
        legacy = Address.objects.create(
            user=self.customer,
            full_name='Legacy Buyer',
            phone_number='9876543210',
            address_line_1='12 Legacy Lane',
            city='Vijayawada',
            state='Aandra Pradesh',
            postal_code='520001',
            country='India',
        )
        listing = self.client.get(self.list_url)
        self.assertEqual(listing.status_code, 200)
        legacy_item = next(item for item in listing.data['addresses'] if item['id'] == legacy.pk)
        self.assertEqual(legacy_item['state'], 'Aandra Pradesh')
