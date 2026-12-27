from django.test import SimpleTestCase
from django.urls import reverse


class AddressURLCompatibilityTests(SimpleTestCase):
    def test_address_routes_keep_their_existing_paths_and_names(self):
        self.assertEqual(
            reverse('customer-addresses'),
            '/api/accounts/addresses/',
        )
        self.assertEqual(
            reverse('customer-address-detail', kwargs={'address_id': 42}),
            '/api/accounts/addresses/42/',
        )
        self.assertEqual(
            reverse('set-default-address', kwargs={'address_id': 42}),
            '/api/accounts/addresses/42/set-default/',
        )
