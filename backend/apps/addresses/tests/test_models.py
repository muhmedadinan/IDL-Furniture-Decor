from django.test import SimpleTestCase

from apps.addresses.models import Address


class AddressModelTests(SimpleTestCase):
    def test_address_keeps_its_fields_and_ownership_relationship(self):
        self.assertEqual(Address._meta.label, 'addresses.Address')
        self.assertEqual(Address._meta.db_table, 'accounts_address')

        expected_fields = {
            'full_name': ('CharField', 150),
            'phone_number': ('CharField', 20),
            'address_type': ('CharField', 10),
            'address_line_1': ('CharField', 255),
            'address_line_2': ('CharField', 255),
            'city': ('CharField', 100),
            'state': ('CharField', 100),
            'postal_code': ('CharField', 20),
            'country': ('CharField', 100),
        }
        for field_name, (field_type, max_length) in expected_fields.items():
            field = Address._meta.get_field(field_name)
            self.assertEqual(field.get_internal_type(), field_type)
            self.assertEqual(field.max_length, max_length)

        user_field = Address._meta.get_field('user')
        self.assertEqual(user_field.remote_field.model._meta.label, 'accounts.User')
        self.assertEqual(user_field.remote_field.related_name, 'addresses')
        self.assertEqual(user_field.remote_field.on_delete.__name__, 'CASCADE')

        self.assertEqual(Address._meta.get_field('address_type').default, 'home')
        self.assertEqual(Address._meta.get_field('country').default, 'India')
        self.assertTrue(Address._meta.get_field('address_line_2').blank)
        self.assertFalse(Address._meta.get_field('address_line_2').null)
        self.assertTrue(Address._meta.get_field('created_at').auto_now_add)
        self.assertTrue(Address._meta.get_field('updated_at').auto_now)
        self.assertFalse(Address._meta.get_field('is_default').default)
