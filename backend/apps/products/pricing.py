"""Authoritative GST-inclusive product price calculations."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN

from django.db.models import (
    BigIntegerField,
    Case,
    DecimalField,
    ExpressionWrapper,
    F,
    IntegerField,
    Value,
    When,
)
from django.db.models.lookups import Exact, GreaterThan
from django.db.models.functions import Cast, Floor, Mod


CENT = Decimal('0.01')
HUNDRED = Decimal('100.00')


@dataclass(frozen=True)
class ProductPrice:
    original_price: Decimal
    discount_percentage: Decimal
    selling_price: Decimal
    savings: Decimal


def calculate_product_price(original_price, discount_percentage):
    """Calculate one discounted inclusive price using the project's half-even cents."""
    try:
        original = Decimal(str(original_price))
        discount = Decimal(str(discount_percentage))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError('Product prices and discounts must be valid decimal values.') from exc

    if not original.is_finite() or original <= 0:
        raise ValueError('Original product price must be a positive finite amount.')
    if not discount.is_finite() or discount < 0 or discount > Decimal('99.00'):
        raise ValueError('Discount percentage must be between 0 and 99.')

    selling = (original * (HUNDRED - discount) / HUNDRED).quantize(
        CENT,
        rounding=ROUND_HALF_EVEN,
    )
    return ProductPrice(
        original_price=original,
        discount_percentage=discount,
        selling_price=selling,
        savings=(original - selling).quantize(CENT, rounding=ROUND_HALF_EVEN),
    )


def discounted_price_expression():
    """Return a database expression matching Decimal ROUND_HALF_EVEN to cents.

    Product listing filters and ordering must use the same rounded amount that
    cart and order calculations expose. PostgreSQL's numeric ROUND uses
    half-away-from-zero, so this explicitly applies half-even rounding.
    """
    calculation_field = DecimalField(max_digits=32, decimal_places=12)
    percentage_field = DecimalField(max_digits=5, decimal_places=2)
    factor = ExpressionWrapper(
        Value(HUNDRED, output_field=percentage_field) - F('discount_percentage'),
        output_field=percentage_field,
    )
    unrounded = ExpressionWrapper(
        F('price') * factor / Value(HUNDRED, output_field=percentage_field),
        output_field=calculation_field,
    )
    scaled = ExpressionWrapper(
        unrounded * Value(Decimal('100'), output_field=DecimalField(max_digits=3, decimal_places=0)),
        output_field=calculation_field,
    )
    floor_cents = Floor(scaled)
    fraction = ExpressionWrapper(
        scaled - floor_cents,
        output_field=calculation_field,
    )
    floor_integer = Cast(floor_cents, BigIntegerField())
    half = Value(Decimal('0.5'), output_field=calculation_field)
    round_up = Case(
        When(
            condition=GreaterThan(fraction, half),
            then=Value(1),
        ),
        When(
            condition=(
                Exact(fraction, half)
                & Exact(Mod(floor_integer, Value(2)), Value(1))
            ),
            then=Value(1),
        ),
        default=Value(0),
        output_field=IntegerField(),
    )
    rounded_cents = ExpressionWrapper(
        floor_integer + round_up,
        output_field=BigIntegerField(),
    )
    return Cast(
        ExpressionWrapper(
            Cast(rounded_cents, calculation_field)
            / Value(Decimal('100'), output_field=DecimalField(max_digits=3, decimal_places=0)),
            output_field=DecimalField(max_digits=14, decimal_places=2),
        ),
        DecimalField(max_digits=12, decimal_places=2),
    )
