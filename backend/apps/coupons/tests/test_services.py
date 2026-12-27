from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.coupons.models import Coupon
from apps.coupons.services import (
    CouponInactive,
    CouponNotEligible,
    CouponNotFound,
    calculate_coupon_discount,
)


class CouponServiceTests(TestCase):
    def make_coupon(self, code, discount_type, discount_value, **kwargs):
        return Coupon.objects.create(
            code=code,
            discount_type=discount_type,
            discount_value=Decimal(discount_value),
            **kwargs,
        )

    def test_no_coupon_returns_zero_and_does_not_query_coupon_records(self):
        self.assertEqual(
            calculate_coupon_discount(code=None, discounted_product_subtotal=Decimal('9000.00')),
            Decimal('0.00'),
        )
        self.assertEqual(Coupon.objects.count(), 0)

    def test_fixed_coupon_is_eligible_only_above_five_thousand(self):
        self.make_coupon('ADMIN-FIXED', Coupon.DiscountType.FIXED, '300.00')
        self.assertEqual(
            calculate_coupon_discount(code='admin-fixed', discounted_product_subtotal='5000.01'),
            Decimal('300.00'),
        )
        with self.assertRaises(CouponNotEligible):
            calculate_coupon_discount(code='ADMIN-FIXED', discounted_product_subtotal='5000.00')
        self.assertEqual(
            calculate_coupon_discount(code='ADMIN-FIXED', discounted_product_subtotal='16000.00'),
            Decimal('300.00'),
        )

    def test_percentage_coupon_is_available_only_in_inclusive_ten_to_fifteen_thousand_band(self):
        self.make_coupon('ADMIN-PERCENT', Coupon.DiscountType.PERCENTAGE, '10.00')
        self.assertEqual(
            calculate_coupon_discount(code='ADMIN-PERCENT', discounted_product_subtotal='10000.00'),
            Decimal('1000.00'),
        )
        self.assertEqual(
            calculate_coupon_discount(code='ADMIN-PERCENT', discounted_product_subtotal='15000.00'),
            Decimal('1500.00'),
        )
        for subtotal in ('9999.99', '15000.01'):
            with self.subTest(subtotal=subtotal), self.assertRaises(CouponNotEligible):
                calculate_coupon_discount(code='ADMIN-PERCENT', discounted_product_subtotal=subtotal)

    def test_percentage_calculation_preserves_exact_decimal_until_checkout_rounding(self):
        self.make_coupon('TEN-PERCENT', Coupon.DiscountType.PERCENTAGE, '10.00')
        self.assertEqual(
            calculate_coupon_discount(code='TEN-PERCENT', discounted_product_subtotal='10000.05'),
            Decimal('1000.00'),
        )

    def test_inactive_expired_and_unknown_codes_are_rejected(self):
        now = timezone.now()
        self.make_coupon('INACTIVE', Coupon.DiscountType.FIXED, '300.00', is_active=False)
        self.make_coupon(
            'EXPIRED', Coupon.DiscountType.FIXED, '300.00',
            valid_until=now - timedelta(seconds=1),
        )
        self.make_coupon(
            'FUTURE', Coupon.DiscountType.FIXED, '300.00',
            valid_from=now + timedelta(seconds=1),
        )
        with self.assertRaises(CouponInactive):
            calculate_coupon_discount(code='INACTIVE', discounted_product_subtotal='6000.00', now=now)
        with self.assertRaises(CouponInactive):
            calculate_coupon_discount(code='EXPIRED', discounted_product_subtotal='6000.00', now=now)
        with self.assertRaises(CouponInactive):
            calculate_coupon_discount(code='FUTURE', discounted_product_subtotal='6000.00', now=now)
        with self.assertRaises(CouponNotFound):
            calculate_coupon_discount(code='NOT-SEEDED', discounted_product_subtotal='6000.00', now=now)

    def test_coupon_codes_are_normalized_and_case_insensitively_unique(self):
        self.make_coupon('admin-code', Coupon.DiscountType.FIXED, '300.00')
        with self.assertRaises(ValidationError):
            self.make_coupon('ADMIN-CODE', Coupon.DiscountType.FIXED, '300.00')
