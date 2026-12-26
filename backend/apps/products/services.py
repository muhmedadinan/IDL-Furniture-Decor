"""Product and commerce configuration helpers."""

from django.core.exceptions import ValidationError

from .constants import MAX_CART_ITEM_QUANTITY
from .models import CommerceConfiguration


class CommerceConfigurationUnavailable(Exception):
    """Raised when the required singleton shipping configuration is missing."""


def get_order_shipping_amount_inclusive(*, using='default', lock=False):
    """Read the persisted GST-inclusive shipping amount, optionally with a row lock."""
    configuration = CommerceConfiguration.objects.using(using)
    if lock:
        configuration = configuration.select_for_update()
    try:
        return configuration.get(
            pk=CommerceConfiguration.SINGLETON_PK,
        ).shipping_amount_inclusive
    except CommerceConfiguration.DoesNotExist as exc:
        raise CommerceConfigurationUnavailable from exc


def _validate_quantity(product, quantity):
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        raise ValidationError({'quantity': 'Quantity must be a positive integer.'})
    if quantity > min(MAX_CART_ITEM_QUANTITY, product.maximum_quantity_per_customer):
        raise ValidationError({
            'quantity': f'Quantity cannot exceed this product limit of {min(MAX_CART_ITEM_QUANTITY, product.maximum_quantity_per_customer)} per order.'
        })
    if quantity > product.available_stock:
        raise ValidationError({'quantity': f'Only {product.available_stock} unit(s) are currently available.'})


def _snapshots(customer, address):
    if address.user_id != customer.pk:
        raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
    return {
        'customer_name_snapshot': address.full_name,
        'customer_mobile_snapshot': address.phone_number,
        'delivery_address_line_1_snapshot': address.address_line_1,
        'delivery_address_line_2_snapshot': address.address_line_2,
        'delivery_city_snapshot': address.city,
        'delivery_state_snapshot': address.state,
        'delivery_postal_code_snapshot': address.postal_code,
        'delivery_country_snapshot': address.country,
    }
