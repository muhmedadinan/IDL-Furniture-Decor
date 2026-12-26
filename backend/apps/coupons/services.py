from decimal import Decimal, ROUND_HALF_EVEN

from django.core.exceptions import ValidationError
from django.utils import timezone

from common.money import _money

from .models import Coupon


ZERO = Decimal('0.00')
FIXED_DISCOUNT = Decimal('300.00')
PERCENTAGE_DISCOUNT = Decimal('10.00')
MINIMUM_PRODUCT_SUBTOTAL = Decimal('5000.00')
PERCENTAGE_MINIMUM_SUBTOTAL = Decimal('10000.00')
PERCENTAGE_MAXIMUM_SUBTOTAL = Decimal('15000.00')


class CouponError(Exception):
    """Base exception for coupon validation failures."""


class CouponNotFound(CouponError):
    pass


class CouponInactive(CouponError):
    pass


class CouponNotEligible(CouponError):
    pass


def calculate_coupon_discount(*, code, discounted_product_subtotal, now=None, using='default'):
    """Return the discount for one code using the backend-computed product subtotal.

    Pass ``code=None`` to represent no coupon (including removal). Percentage
    results are rounded to currency cents using the approved banker's rounding
    rule so the persisted quote and Razorpay paise amount agree.
    """
    subtotal = _money(discounted_product_subtotal, 'discounted_product_subtotal')
    if code is None or (isinstance(code, str) and not code.strip()):
        return ZERO
    if not isinstance(code, str) or not code.strip():
        raise CouponNotFound('Enter a valid coupon code.')

    coupon = Coupon.objects.using(using).filter(code__iexact=code.strip()).first()
    if coupon is None:
        raise CouponNotFound('Coupon code was not found.')

    current_time = now or timezone.now()
    if not coupon.is_active:
        raise CouponInactive('This coupon is inactive.')
    if coupon.valid_from is not None and coupon.valid_from > current_time:
        raise CouponInactive('This coupon is not active yet.')
    if coupon.valid_until is not None and current_time >= coupon.valid_until:
        raise CouponInactive('This coupon has expired.')
    if subtotal <= MINIMUM_PRODUCT_SUBTOTAL:
        raise CouponNotEligible('Coupons require a discounted product subtotal above ₹5,000.')

    if coupon.discount_type == Coupon.DiscountType.FIXED:
        return FIXED_DISCOUNT
    if coupon.discount_type == Coupon.DiscountType.PERCENTAGE:
        if not PERCENTAGE_MINIMUM_SUBTOTAL <= subtotal <= PERCENTAGE_MAXIMUM_SUBTOTAL:
            raise CouponNotEligible('The 10% coupon is available only from ₹10,000 through ₹15,000.')
        return (subtotal * PERCENTAGE_DISCOUNT / Decimal('100.00')).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_EVEN,
        )

    # The database constraint should prevent unknown types, but retain a safe
    # runtime failure for malformed legacy or manually inserted rows.
    raise CouponNotEligible('This coupon type is not supported.')


def preview_coupon_discount(*, code, discounted_product_subtotal, now=None, using='default'):
    """Validate one coupon code and return ``(coupon, discount_amount)``.

    Reuses ``calculate_coupon_discount`` so preview and checkout apply the
    exact same eligibility, validity, and rounding rules.
    """
    discount_amount = calculate_coupon_discount(
        code=code,
        discounted_product_subtotal=discounted_product_subtotal,
        now=now,
        using=using,
    )
    if not isinstance(code, str) or not code.strip():
        return None, discount_amount
    coupon = Coupon.objects.using(using).filter(code__iexact=code.strip()).first()
    return coupon, discount_amount
