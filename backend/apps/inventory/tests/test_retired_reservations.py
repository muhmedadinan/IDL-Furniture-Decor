from django.core.exceptions import ValidationError
from django.core.management import get_commands
from django.test import SimpleTestCase

from apps.inventory.models import InventoryReservation


class RetiredReservationTests(SimpleTestCase):
    def test_expiry_command_is_no_longer_registered(self):
        self.assertNotIn('expire_online_reservations', get_commands())

    def test_legacy_reservation_rows_are_read_only(self):
        reservation = InventoryReservation(
            order_item_id=1,
            quantity=1,
        )
        with self.assertRaisesMessage(ValidationError, 'reservations are retired'):
            reservation.save()

    def test_legacy_reservation_rows_cannot_be_deleted(self):
        reservation = InventoryReservation(pk=1)
        with self.assertRaisesMessage(ValidationError, 'retained as audit records'):
            reservation.delete()
