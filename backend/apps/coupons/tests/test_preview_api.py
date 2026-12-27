from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.auth.models import User
from apps.cart.models import Cart, CartItem
from apps.category.models import Category
from apps.coupons.models import Coupon
from apps.orders.models import CommerceConfiguration
from apps.products.models import Product


class CustomerCouponPreviewAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.customer = User.objects.create_user(
            username='coupon-preview-customer',
            email='coupon-preview-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='coupon-preview-admin',
            email='coupon-preview-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        CommerceConfiguration.objects.update_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        self.category = Category.objects.create(name='Coupon Preview Furniture')
        self.product = Product.objects.create(
            name='Coupon Preview Sofa',
            price=Decimal('6000.00'),
            discount_percentage=Decimal('0.00'),
            stock_quantity=10,
            is_published=True,
            category=self.category,
        )
        self.cart = Cart.objects.create(customer=self.customer)
        self.item = CartItem.objects.create(cart=self.cart, product=self.product, quantity=1)

    def test_preview_requires_authenticated_customer(self):
        response = self.client.post('/api/coupons/preview/', {'coupon_code': 'SAVE300'}, format='json')
        self.assertEqual(response.status_code, 401)

        self.client.force_authenticate(user=self.admin)
        response = self.client.post('/api/coupons/preview/', {'coupon_code': 'SAVE300'}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_fixed_coupon_preview_uses_backend_cart_and_shipping(self):
        Coupon.objects.create(
            code='SAVE300',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
        )
        self.client.force_authenticate(user=self.customer)
        response = self.client.post('/api/coupons/preview/', {'coupon_code': ' save300 '}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['coupon']['code'], 'SAVE300')
        self.assertEqual(response.data['coupon']['discount_amount'], '300.00')
        self.assertEqual(response.data['summary']['discounted_product_subtotal'], '6000.00')
        self.assertEqual(response.data['summary']['shipping_amount_inclusive'], '100.00')
        self.assertEqual(response.data['summary']['estimated_total_before_wallet'], '5800.00')

    def test_percentage_coupon_preview_respects_inclusive_band_and_product_discount(self):
        Coupon.objects.create(
            code='TENOFF',
            discount_type=Coupon.DiscountType.PERCENTAGE,
            discount_value=Decimal('10.00'),
        )
        self.product.price = Decimal('12500.00')
        self.product.discount_percentage = Decimal('20.00')
        self.product.save(update_fields=('price', 'discount_percentage'))

        self.client.force_authenticate(user=self.customer)
        response = self.client.post('/api/coupons/preview/', {'coupon_code': 'TENOFF'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['summary']['original_product_subtotal'], '12500.00')
        self.assertEqual(response.data['summary']['product_discount_total'], '2500.00')
        self.assertEqual(response.data['summary']['discounted_product_subtotal'], '10000.00')
        self.assertEqual(response.data['coupon']['discount_amount'], '1000.00')
        self.assertEqual(response.data['summary']['estimated_total_before_wallet'], '9100.00')

    def test_ineligible_expired_and_unknown_coupons_return_clear_errors(self):
        now = timezone.now()
        Coupon.objects.create(
            code='EXPIRED',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
            valid_until=now - timedelta(minutes=5),
        )
        Coupon.objects.create(
            code='SAVE300',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
        )
        self.client.force_authenticate(user=self.customer)

        unknown = self.client.post('/api/coupons/preview/', {'coupon_code': 'NOPE'}, format='json')
        self.assertEqual(unknown.status_code, 404)
        self.assertFalse(unknown.data['success'])

        expired = self.client.post('/api/coupons/preview/', {'coupon_code': 'EXPIRED'}, format='json')
        self.assertEqual(expired.status_code, 400)
        self.assertIn('expired', expired.data['message'].lower())

        self.product.price = Decimal('5000.00')
        self.product.save(update_fields=('price',))
        ineligible = self.client.post('/api/coupons/preview/', {'coupon_code': 'SAVE300'}, format='json')
        self.assertEqual(ineligible.status_code, 400)
        self.assertIn('5,000', ineligible.data['message'])

    def test_preview_rejects_unknown_fields_and_does_not_mutate_cart_or_stock(self):
        Coupon.objects.create(
            code='SAVE300',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
        )
        self.client.force_authenticate(user=self.customer)
        rejected = self.client.post(
            '/api/coupons/preview/',
            {'coupon_code': 'SAVE300', 'subtotal': '99999.00'},
            format='json',
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('subtotal', rejected.data['errors'])

        self.client.post('/api/coupons/preview/', {'coupon_code': 'SAVE300'}, format='json')
        self.product.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 10)
        self.assertEqual(self.item.quantity, 1)

    def test_offer_discounts_shift_coupon_thresholds_and_exclude_shipping(self):
        from apps.offers.models import Offer

        now = timezone.now()
        Coupon.objects.create(
            code='SAVE300',
            discount_type=Coupon.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
        )
        Coupon.objects.create(
            code='TENOFF',
            discount_type=Coupon.DiscountType.PERCENTAGE,
            discount_value=Decimal('10.00'),
        )
        self.client.force_authenticate(user=self.customer)

        # (a) 5200 - 200 offer = 5000 (+ 100 shipping = 5100) -> SAVE300 ineligible (strictly > 5000).
        self.product.price = Decimal('5200.00')
        self.product.save(update_fields=('price',))
        offer = Offer.objects.create(
            name='Threshold Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('200.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(self.product)
        below_fixed = self.client.post('/api/coupons/preview/', {'coupon_code': 'SAVE300'}, format='json')
        self.assertEqual(below_fixed.status_code, 400)
        self.assertIn('5,000', below_fixed.data['message'])

        # (b) 10500 - 600 offer = 9900 -> TENOFF ineligible (< 10000).
        self.product.price = Decimal('10500.00')
        self.product.save(update_fields=('price',))
        offer.discount_value = Decimal('600.00')
        offer.save(update_fields=('discount_value',))
        below_pct = self.client.post('/api/coupons/preview/', {'coupon_code': 'TENOFF'}, format='json')
        self.assertEqual(below_pct.status_code, 400)

        # (c) 16000 - 1500 offer = 14500 -> TENOFF eligible inside 10000..15000.
        self.product.price = Decimal('16000.00')
        self.product.save(update_fields=('price',))
        offer.discount_value = Decimal('1500.00')
        offer.save(update_fields=('discount_value',))
        inside_pct = self.client.post('/api/coupons/preview/', {'coupon_code': 'TENOFF'}, format='json')
        self.assertEqual(inside_pct.status_code, 200)
        self.assertEqual(inside_pct.data['summary']['offer_discount_total'], '1500.00')
        self.assertEqual(inside_pct.data['summary']['discounted_product_subtotal'], '14500.00')
        self.assertEqual(inside_pct.data['coupon']['discount_amount'], '1450.00')
        self.assertEqual(inside_pct.data['summary']['shipping_amount_inclusive'], '100.00')
        self.assertEqual(inside_pct.data['summary']['estimated_total_before_wallet'], '13150.00')

    def test_cart_and_buy_now_preview_match_with_product_and_offer_discounts(self):
        from apps.offers.models import Offer

        now = timezone.now()
        Coupon.objects.create(
            code='TENOFF',
            discount_type=Coupon.DiscountType.PERCENTAGE,
            discount_value=Decimal('10.00'),
        )
        self.product.price = Decimal('6000.00')
        self.product.discount_percentage = Decimal('10.00')
        self.product.save(update_fields=('price', 'discount_percentage'))
        self.item.quantity = 2
        self.item.save(update_fields=('quantity',))

        offer = Offer.objects.create(
            name='Combo Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('200.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(self.product)

        self.client.force_authenticate(user=self.customer)
        cart_resp = self.client.post('/api/coupons/preview/', {'coupon_code': 'TENOFF'}, format='json')
        buy_now_resp = self.client.post(
            '/api/coupons/preview/',
            {
                'coupon_code': 'TENOFF',
                'buy_now_item': {'product_id': self.product.pk, 'quantity': 2},
            },
            format='json',
        )
        self.assertEqual(cart_resp.status_code, 200)
        self.assertEqual(buy_now_resp.status_code, 200)
        self.assertEqual(cart_resp.data['coupon'], buy_now_resp.data['coupon'])
        self.assertEqual(cart_resp.data['summary'], buy_now_resp.data['summary'])
        self.assertEqual(cart_resp.data['summary']['original_product_subtotal'], '12000.00')
        self.assertEqual(cart_resp.data['summary']['product_discount_total'], '1200.00')
        self.assertEqual(cart_resp.data['summary']['offer_discount_total'], '400.00')
        self.assertEqual(cart_resp.data['summary']['discounted_product_subtotal'], '10400.00')
        self.assertEqual(cart_resp.data['coupon']['discount_amount'], '1040.00')
        self.assertEqual(cart_resp.data['summary']['shipping_amount_inclusive'], '100.00')
        self.assertEqual(cart_resp.data['summary']['estimated_total_before_wallet'], '9460.00')
