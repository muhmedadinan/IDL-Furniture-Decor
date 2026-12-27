from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError

CENT = Decimal('0.01')


def _money(value, field):
    try:
        amount = Decimal(str(value)).quantize(CENT)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field: 'Provide a valid INR amount with at most two decimal places.'})
    if not amount.is_finite() or amount < 0 or Decimal(str(value)) != amount:
        raise ValidationError({field: 'Amount must be nonnegative and use at most two decimal places.'})
    return amount
