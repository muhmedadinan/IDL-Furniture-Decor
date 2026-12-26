from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.auth.models import User
from apps.category.models import Category
from apps.products.models import Product
from apps.offers.models import Offer


class AdminOfferAPITests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='offer-admin', email='offer-admin@example.test',
            password='SecurePass123!', role='admin',
        )
        self.customer = User.objects.create_user(
            username='offer-customer', email='offer-customer@example.test',
            password='SecurePass123!', role='customer',
        )
        self.category = Category.objects.create(name='Offer category')
        self.product = Product.objects.create(
            name='Offer product',
            price=Decimal('500.00'),
            category=self.category,
            stock_quantity=20,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(self.customer)
        self.list_url = reverse('admin-offer-list-create')
        self.now = timezone.now()

    def offer_payload(self, **overrides):
        payload = {
            'name': 'Launch offer',
            'description': 'A test offer',
            'discount_type': 'percentage',
            'discount_value': '10.00',
            'eligible_product_ids': [self.product.pk],
            'eligible_category_ids': [],
            'starts_at': self.now.isoformat(),
            'ends_at': (self.now + timedelta(days=30)).isoformat(),
            'is_active': True,
        }
        payload.update(overrides)
        return payload

    def test_admin_offer_crud_activation_and_delete(self):
        created = self.admin_client.post(self.list_url, self.offer_payload(), format='json')
        self.assertEqual(created.status_code, 201)
        offer_id = created.data['offer']['id']
        detail_url = reverse('admin-offer-detail', kwargs={'offer_id': offer_id})

        self.assertEqual(self.admin_client.get(detail_url).status_code, 200)
        updated = self.admin_client.patch(detail_url, {
            'name': 'Updated offer',
            'is_active': False,
        }, format='json')
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data['offer']['status'], 'inactive')

        activated = self.admin_client.patch(detail_url, {'is_active': True}, format='json')
        self.assertEqual(activated.status_code, 200)
        self.assertEqual(activated.data['offer']['status'], 'active')
        self.assertEqual(self.admin_client.delete(detail_url).status_code, 200)
        self.assertFalse(Offer.objects.filter(pk=offer_id).exists())

    def test_offer_can_target_a_category(self):
        created = self.admin_client.post(
            self.list_url,
            self.offer_payload(
                eligible_product_ids=[],
                eligible_category_ids=[self.category.pk],
            ),
            format='json',
        )

        self.assertEqual(created.status_code, 201)
        self.assertEqual(
            created.data['offer']['eligible_categories'],
            [{'id': self.category.pk, 'name': self.category.name}],
        )
        offer = Offer.objects.get(pk=created.data['offer']['id'])
        self.assertEqual(
            list(offer.eligible_categories.values_list('pk', flat=True)),
            [self.category.pk],
        )

    def test_offer_validation_rejects_invalid_discount_dates_and_targets(self):
        invalid_discount = self.admin_client.post(self.list_url, self.offer_payload(
            discount_value='100.00',
        ), format='json')
        self.assertEqual(invalid_discount.status_code, 400)

        invalid_dates = self.admin_client.post(self.list_url, self.offer_payload(
            ends_at=(self.now - timedelta(days=1)).isoformat(),
        ), format='json')
        self.assertEqual(invalid_dates.status_code, 400)

        invalid_targets = self.admin_client.post(self.list_url, self.offer_payload(
            eligible_product_ids=[],
            eligible_category_ids=[],
        ), format='json')
        self.assertEqual(invalid_targets.status_code, 400)

    def test_offer_endpoints_are_admin_only(self):
        self.assertEqual(self.customer_client.get(self.list_url).status_code, 403)
        self.assertEqual(APIClient().get(self.list_url).status_code, 401)
        self.assertEqual(self.customer_client.post(self.list_url, self.offer_payload(), format='json').status_code, 403)


class OfferPricingServiceTests(TestCase):
    def setUp(self):
        self.now = timezone.now().replace(microsecond=0)
        self.category = Category.objects.create(name='Offer Pricing Category')
        self.product = Product.objects.create(
            name='Offer Pricing Sofa',
            price=Decimal('1000.00'),
            discount_percentage=Decimal('0.00'),
            category=self.category,
            stock_quantity=20,
            maximum_quantity_per_customer=10,
            is_published=True,
        )

    def make_offer(
        self,
        *,
        name,
        discount_type=Offer.DiscountType.FIXED,
        discount_value='100.00',
        starts_at=None,
        ends_at=None,
        is_active=True,
        products=None,
        categories=None,
    ):
        offer = Offer.objects.create(
            name=name,
            discount_type=discount_type,
            discount_value=Decimal(str(discount_value)),
            starts_at=self.now - timedelta(days=1) if starts_at is None else starts_at,
            ends_at=self.now + timedelta(days=1) if ends_at is None else ends_at,
            is_active=is_active,
        )
        if products:
            offer.eligible_products.set(products)
        if categories:
            offer.eligible_categories.set(categories)
        return offer

    def test_selects_single_best_offer_without_stacking_and_breaks_ties_deterministically(self):
        from apps.offers.services import resolve_product_unit_pricing

        self.make_offer(
            name='Fixed 100',
            discount_type=Offer.DiscountType.FIXED,
            discount_value='100.00',
            products=[self.product],
        )
        pct_offer = self.make_offer(
            name='Percent 15',
            discount_type=Offer.DiscountType.PERCENTAGE,
            discount_value='15.00',
            starts_at=self.now - timedelta(hours=5),
            categories=[self.category],
        )
        resolved = resolve_product_unit_pricing([self.product], now=self.now)[self.product.pk]
        self.assertEqual(resolved.offer_id, pct_offer.pk)
        self.assertEqual(resolved.offer_discount_per_unit, Decimal('150.00'))
        self.assertEqual(resolved.final_unit_price, Decimal('850.00'))

        # Equal discount, same starts_at, higher pk wins and overlap is evaluated once.
        tie_higher_pk = self.make_offer(
            name='Tie Higher PK',
            discount_type=Offer.DiscountType.FIXED,
            discount_value='150.00',
            starts_at=self.now - timedelta(hours=5),
            products=[self.product],
            categories=[self.category],
        )
        resolved = resolve_product_unit_pricing([self.product], now=self.now)[self.product.pk]
        self.assertEqual(resolved.offer_id, tie_higher_pk.pk)
        self.assertEqual(resolved.offer_discount_per_unit, Decimal('150.00'))

        # Newer starts_at beats higher pk when discounts tie.
        older_offer = self.make_offer(
            name='Tie Newer Start',
            discount_type=Offer.DiscountType.FIXED,
            discount_value='150.00',
            starts_at=self.now - timedelta(hours=2),
            products=[self.product],
        )
        tie_latest_lower_pk = self.make_offer(
            name='Tie Older Start Higher PK',
            discount_type=Offer.DiscountType.FIXED,
            discount_value='150.00',
            starts_at=self.now - timedelta(hours=3),
            products=[self.product],
        )
        self.assertGreater(tie_latest_lower_pk.pk, older_offer.pk)
        resolved = resolve_product_unit_pricing([self.product], now=self.now)[self.product.pk]
        self.assertEqual(resolved.offer_id, older_offer.pk)
        self.assertEqual(resolved.final_unit_price, Decimal('850.00'))

    def test_respects_active_date_windows_and_excludes_inactive_or_deleted_categories(self):
        from apps.offers.services import resolve_product_unit_pricing

        self.make_offer(name='Inactive', discount_value='400.00', is_active=False, products=[self.product])
        self.make_offer(
            name='Future',
            discount_value='300.00',
            starts_at=self.now + timedelta(seconds=1),
            ends_at=self.now + timedelta(days=2),
            products=[self.product],
        )
        self.make_offer(
            name='Boundary Ended',
            discount_value='300.00',
            starts_at=self.now - timedelta(days=2),
            ends_at=self.now,
            products=[self.product],
        )
        boundary_active = self.make_offer(
            name='Boundary Active',
            discount_value='120.00',
            starts_at=self.now,
            ends_at=self.now + timedelta(seconds=1),
            products=[self.product],
        )
        resolved = resolve_product_unit_pricing([self.product], now=self.now)[self.product.pk]
        self.assertEqual(resolved.offer_id, boundary_active.pk)
        self.assertEqual(resolved.final_unit_price, Decimal('880.00'))

        # Category-targeted offers are excluded when the category is inactive or deleted.
        boundary_active.is_active = False
        boundary_active.save(update_fields=['is_active'])
        self.make_offer(
            name='Category Offer',
            discount_value='200.00',
            categories=[self.category],
        )
        resolved = resolve_product_unit_pricing([self.product], now=self.now)[self.product.pk]
        self.assertEqual(resolved.offer_discount_per_unit, Decimal('200.00'))

        self.category.is_active = False
        self.category.save(update_fields=['is_active'])
        resolved = resolve_product_unit_pricing([self.product], now=self.now)[self.product.pk]
        self.assertIsNone(resolved.offer_id)
        self.assertEqual(resolved.final_unit_price, Decimal('1000.00'))

        deleted_category = Category.objects.create(name='Deleted Offer Category')
        deleted_product = Product.objects.create(
            name='Deleted Category Product',
            price=Decimal('1000.00'),
            category=deleted_category,
            stock_quantity=5,
            is_published=True,
        )
        self.make_offer(
            name='Deleted Category Offer',
            discount_value='200.00',
            categories=[deleted_category],
        )
        resolved = resolve_product_unit_pricing([deleted_product], now=self.now)[deleted_product.pk]
        self.assertEqual(resolved.offer_discount_per_unit, Decimal('200.00'))

        deleted_product.delete()
        deleted_category.delete()
        deleted_category.refresh_from_db()
        self.assertTrue(deleted_category.is_deleted)
        resolved = resolve_product_unit_pricing([deleted_product], now=self.now)[deleted_product.pk]
        self.assertIsNone(resolved.offer_id)
        self.assertEqual(resolved.final_unit_price, Decimal('1000.00'))

    def test_applies_product_discount_before_offer_with_half_even_rounding_and_floor(self):
        from apps.offers.services import resolve_product_unit_pricing

        discounted = Product.objects.create(
            name='Product Disc First',
            price=Decimal('100.01'),
            discount_percentage=Decimal('12.50'),
            category=self.category,
            stock_quantity=5,
            is_published=True,
        )
        half_even_tie = Product.objects.create(
            name='Half Even Tie',
            price=Decimal('10.05'),
            discount_percentage=Decimal('0.00'),
            category=self.category,
            stock_quantity=5,
            is_published=True,
        )
        floored = Product.objects.create(
            name='Floored Product',
            price=Decimal('10.00'),
            discount_percentage=Decimal('0.00'),
            category=self.category,
            stock_quantity=5,
            is_published=True,
        )
        self.make_offer(
            name='Ten Percent',
            discount_type=Offer.DiscountType.PERCENTAGE,
            discount_value='10.00',
            products=[discounted, half_even_tie],
        )
        self.make_offer(
            name='Huge Fixed',
            discount_type=Offer.DiscountType.FIXED,
            discount_value='50.00',
            products=[floored],
        )

        pricing = resolve_product_unit_pricing([discounted, half_even_tie, floored], now=self.now)

        # 100.01 * 0.875 = 87.50875 -> 87.51; 10% of 87.51 = 8.751 -> 8.75; final = 78.76
        self.assertEqual(pricing[discounted.pk].base_selling_price, Decimal('87.51'))
        self.assertEqual(pricing[discounted.pk].product_savings, Decimal('12.50'))
        self.assertEqual(pricing[discounted.pk].offer_discount_per_unit, Decimal('8.75'))
        self.assertEqual(pricing[discounted.pk].final_unit_price, Decimal('78.76'))
        self.assertEqual(pricing[discounted.pk].total_savings, Decimal('21.25'))

        # 10% of 10.05 = 1.005 -> ROUND_HALF_EVEN = 1.00; final = 9.05
        self.assertEqual(pricing[half_even_tie.pk].offer_discount_per_unit, Decimal('1.00'))
        self.assertEqual(pricing[half_even_tie.pk].final_unit_price, Decimal('9.05'))

        # Capped so final price never drops below ₹0.01.
        self.assertEqual(pricing[floored.pk].offer_discount_per_unit, Decimal('9.99'))
        self.assertEqual(pricing[floored.pk].final_unit_price, Decimal('0.01'))
        self.assertEqual(pricing[floored.pk].total_savings, Decimal('9.99'))

        # A ₹0.01 product cannot accept any further Offer discount.
        penny = Product.objects.create(
            name='Penny Product',
            price=Decimal('0.01'),
            discount_percentage=Decimal('0.00'),
            category=self.category,
            stock_quantity=5,
            is_published=True,
        )
        self.make_offer(name='Penny Fixed', discount_value='5.00', products=[penny])
        penny_price = resolve_product_unit_pricing([penny], now=self.now)[penny.pk]
        self.assertIsNone(penny_price.offer_id)
        self.assertEqual(penny_price.offer_discount_per_unit, Decimal('0.00'))
        self.assertEqual(penny_price.final_unit_price, Decimal('0.01'))
