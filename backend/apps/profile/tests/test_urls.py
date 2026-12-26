from django.test import SimpleTestCase
from django.urls import reverse


class ProfileURLCompatibilityTests(SimpleTestCase):
    def test_customer_profile_routes_keep_their_existing_paths(self):
        self.assertEqual(
            reverse('customer-profile'),
            '/api/accounts/profile/',
        )
        self.assertEqual(
            reverse('profile-image-upload'),
            '/api/accounts/profile/image/',
        )

    def test_admin_customer_routes_keep_their_existing_paths(self):
        self.assertEqual(
            reverse('admin-customer-list'),
            '/api/admin/customers/',
        )
        self.assertEqual(
            reverse('admin-customer-detail', kwargs={'customer_id': 42}),
            '/api/admin/customers/42/',
        )
        self.assertEqual(
            reverse('admin-customer-block', kwargs={'customer_id': 42}),
            '/api/admin/customers/42/block/',
        )
        self.assertEqual(
            reverse('admin-customer-unblock', kwargs={'customer_id': 42}),
            '/api/admin/customers/42/unblock/',
        )
