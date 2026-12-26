from decimal import Decimal
from io import BytesIO
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, models, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.test.utils import override_settings
from PIL import Image
from rest_framework.test import APIClient

from apps.auth.models import User
from apps.products.constants import MAX_CART_ITEM_QUANTITY
from apps.category.models import Category
from apps.products.models import Product, ProductImage
from apps.wishlist.models import Wishlist, WishlistItem
from .models import Cart, CartItem


LOCAL_TEST_STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}

class CartModelTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='cart-customer-one',
            email='cart-customer-one@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='cart-customer-two',
            email='cart-customer-two@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.category = Category.objects.create(name='Cart Products')
        self.product = Product.objects.create(
            name='Cart Product',
            price=Decimal('100.00'),
            category=self.category,
        )

    def test_cart_creation_has_customer_relationship_and_timestamps(self):
        cart = Cart.objects.create(customer=self.customer)

        self.assertEqual(cart.customer, self.customer)
        self.assertEqual(self.customer.cart, cart)
        self.assertIsNotNone(cart.created_at)
        self.assertIsNotNone(cart.updated_at)

    def test_customer_can_have_only_one_cart(self):
        Cart.objects.create(customer=self.customer)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Cart.objects.create(customer=self.customer)

    def test_cart_item_relationships_and_timestamps(self):
        cart = Cart.objects.create(customer=self.customer)
        item = CartItem.objects.create(cart=cart, product=self.product, quantity=2)

        self.assertEqual(item.cart, cart)
        self.assertEqual(cart.items.get(), item)
        self.assertEqual(item.product, self.product)
        self.assertEqual(self.product.cart_items.get(), item)
        self.assertIsNotNone(item.created_at)
        self.assertIsNotNone(item.updated_at)
        cart_price_fields = {'price', 'subtotal', 'total'}
        cart_fields = {field.name for field in Cart._meta.fields}
        item_fields = {field.name for field in CartItem._meta.fields}
        self.assertTrue(cart_price_fields.isdisjoint(cart_fields | item_fields))

    def test_duplicate_product_is_rejected_within_one_cart(self):
        cart = Cart.objects.create(customer=self.customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CartItem.objects.create(cart=cart, product=self.product, quantity=2)

    def test_same_product_can_be_added_to_different_customer_carts(self):
        first_cart = Cart.objects.create(customer=self.customer)
        second_cart = Cart.objects.create(customer=self.other_customer)

        first_item = CartItem.objects.create(cart=first_cart, product=self.product, quantity=1)
        second_item = CartItem.objects.create(cart=second_cart, product=self.product, quantity=3)

        self.assertNotEqual(first_item.pk, second_item.pk)
        self.assertEqual(first_item.product, second_item.product)

    def test_quantity_must_be_greater_than_zero(self):
        cart = Cart.objects.create(customer=self.customer)

        for quantity in (0, -1):
            with self.subTest(quantity=quantity):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        CartItem.objects.create(
                            cart=cart,
                            product=self.product,
                            quantity=quantity,
                        )

    def test_product_cannot_be_physically_deleted_while_in_a_cart(self):
        cart = Cart.objects.create(customer=self.customer)
        CartItem.objects.create(cart=cart, product=self.product, quantity=1)

        with self.assertRaises(ProtectedError):
            models.Model.delete(self.product)

    def test_quantity_limit_is_shared_and_99_is_allowed(self):
        self.assertEqual(MAX_CART_ITEM_QUANTITY, 99)
        cart = Cart.objects.create(customer=self.customer)
        item = CartItem.objects.create(
            cart=cart,
            product=self.product,
            quantity=MAX_CART_ITEM_QUANTITY,
        )

        self.assertEqual(item.quantity, 99)


class CartAPITests(TestCase):
    cart_url = '/api/cart/'
    items_url = '/api/cart/items/'

    def setUp(self):
        self.customer = User.objects.create_user(
            username='cart-api-customer',
            email='cart-api-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='cart-api-other',
            email='cart-api-other@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='cart-api-admin',
            email='cart-api-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.category = Category.objects.create(name='Cart API Category')
        self.product = Product.objects.create(
            name='Cart API Product',
            price=Decimal('12.50'),
            category=self.category,
            stock_quantity=8,
            is_published=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    def add_item(self, product_id=None, quantity=1, **extra):
        payload = {'product_id': product_id or self.product.id, 'quantity': quantity, **extra}
        return self.client.post(self.items_url, payload, format='json')

    def test_anonymous_access_is_rejected(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.cart_url)
        self.assertEqual(response.status_code, 401)

    def test_admin_access_is_rejected(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get(self.cart_url)
        self.assertEqual(response.status_code, 403)

    def test_get_creates_and_returns_only_the_authenticated_customers_cart(self):
        response = self.client.get(self.cart_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['cart']['items'], [])
        self.assertEqual(Cart.objects.get(customer=self.customer).id, response.data['cart']['id'])
        self.assertFalse(Cart.objects.filter(customer=self.other_customer).exists())

    def test_add_product_returns_authoritative_price_subtotal_and_total(self):
        response = self.add_item(quantity=2)

        self.assertEqual(response.status_code, 200)
        cart = response.data['cart']
        item = cart['items'][0]
        self.assertEqual(item['product']['id'], self.product.id)
        self.assertEqual(
            item['product']['category'],
            {
                'id': self.category.pk,
                'name': self.category.name,
                'slug': self.category.slug,
            },
        )
        self.assertEqual(item['unit_price'], '12.50')
        self.assertEqual(item['quantity'], 2)
        self.assertEqual(item['product']['maximum_quantity_per_customer'], 99)
        self.assertEqual(item['item_subtotal'], '25.00')
        self.assertEqual(cart['total'], '25.00')

    def test_cart_uses_restricted_stock_for_validation_and_availability(self):
        self.add_item(quantity=1)
        Product._base_manager.filter(pk=self.product.pk).update(
            quarantined_quantity=7,
        )

        cart_response = self.client.get(self.cart_url)
        self.assertEqual(
            cart_response.data['cart']['items'][0]['product']['availability'],
            'in_stock',
        )
        rejected = self.add_item(quantity=2)
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('available stock', rejected.data['errors']['quantity'][0])

        Product._base_manager.filter(pk=self.product.pk).update(
            quarantined_quantity=8,
        )
        out_of_stock_cart = self.client.get(self.cart_url)
        self.assertEqual(
            out_of_stock_cart.data['cart']['items'][0]['product']['availability'],
            'out_of_stock',
        )
        self.assertEqual(self.add_item().status_code, 400)

    def test_cart_response_includes_customer_safe_product_image_data(self):
        with tempfile.TemporaryDirectory() as media_directory:
            with override_settings(
                MEDIA_ROOT=media_directory,
                STORAGES=LOCAL_TEST_STORAGES,
            ):
                image_data = BytesIO()
                Image.new('RGB', (120, 120), color=(30, 30, 30)).save(
                    image_data,
                    format='JPEG',
                )
                ProductImage.objects.create(
                    product=self.product,
                    image=SimpleUploadedFile(
                        'cart-image.jpg', image_data.getvalue(), content_type='image/jpeg',
                    ),
                    alt_text='Cart product image',
                    is_primary=True,
                )

                response = self.add_item()

        self.assertEqual(response.status_code, 200)
        image = response.data['cart']['items'][0]['product']['images'][0]
        self.assertEqual(image['alt_text'], 'Cart product image')
        self.assertTrue(image['image'])

    def test_adding_existing_product_increments_quantity_without_duplicate(self):
        self.assertEqual(self.add_item(quantity=2).status_code, 200)
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        response = self.add_item(quantity=3)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(CartItem.objects.filter(cart__customer=self.customer).count(), 1)
        self.assertEqual(response.data['cart']['items'][0]['quantity'], 5)
        self.assertFalse(WishlistItem.objects.filter(
            wishlist=wishlist,
            product=self.product,
        ).exists())

    def test_successful_add_removes_only_the_current_customers_matching_wishlist_item(self):
        customer_wishlist = Wishlist.objects.create(customer=self.customer)
        other_wishlist = Wishlist.objects.create(customer=self.other_customer)
        another_product = Product.objects.create(
            name='Another Cart API Product',
            price=Decimal('20.00'),
            category=self.category,
            stock_quantity=3,
            is_published=True,
        )
        matching_item = WishlistItem.objects.create(
            wishlist=customer_wishlist,
            product=self.product,
        )
        other_customer_item = WishlistItem.objects.create(
            wishlist=other_wishlist,
            product=self.product,
        )
        unrelated_item = WishlistItem.objects.create(
            wishlist=customer_wishlist,
            product=another_product,
        )

        response = self.add_item()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertTrue(CartItem.objects.filter(
            cart__customer=self.customer,
            product=self.product,
        ).exists())
        self.assertFalse(WishlistItem.objects.filter(pk=matching_item.pk).exists())
        self.assertTrue(WishlistItem.objects.filter(pk=other_customer_item.pk).exists())
        self.assertTrue(WishlistItem.objects.filter(pk=unrelated_item.pk).exists())

    def test_failed_add_keeps_the_customers_wishlist_item(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        self.product.stock_quantity = 0
        self.product.save(update_fields=['stock_quantity'])

        response = self.add_item()

        self.assertEqual(response.status_code, 400)
        self.assertTrue(WishlistItem.objects.filter(pk=item.pk).exists())
        self.assertFalse(CartItem.objects.filter(
            cart__customer=self.customer,
            product=self.product,
        ).exists())

    def test_add_validates_resulting_quantity_against_maximum_and_stock(self):
        self.assertEqual(self.add_item(quantity=6).status_code, 200)
        too_many = self.add_item(quantity=3)
        self.assertEqual(too_many.status_code, 400)
        self.assertIn('quantity', too_many.data['errors'])

        self.product.stock_quantity = 100
        self.product.save(update_fields=['stock_quantity'])
        max_exceeded = self.add_item(quantity=94)
        self.assertEqual(max_exceeded.status_code, 400)

    def test_add_enforces_custom_limit_including_existing_cart_quantity(self):
        self.product.maximum_quantity_per_customer = 3
        self.product.save(update_fields=('maximum_quantity_per_customer',))

        added = self.add_item(quantity=2)
        self.assertEqual(added.status_code, 200)
        self.assertEqual(
            added.data['cart']['items'][0]['product']['maximum_quantity_per_customer'],
            3,
        )

        allowed_to_limit = self.add_item(quantity=1)
        self.assertEqual(allowed_to_limit.status_code, 200)
        self.assertEqual(allowed_to_limit.data['cart']['items'][0]['quantity'], 3)

        beyond_limit = self.add_item(quantity=1)
        self.assertEqual(beyond_limit.status_code, 400)
        self.assertIn('quantity', beyond_limit.data['errors'])
        self.assertEqual(CartItem.objects.get(cart__customer=self.customer).quantity, 3)

    def test_update_enforces_custom_limit_but_allows_reduction(self):
        self.product.maximum_quantity_per_customer = 3
        self.product.save(update_fields=('maximum_quantity_per_customer',))
        self.add_item(quantity=2)
        item = CartItem.objects.get(cart__customer=self.customer)

        rejected = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 4}, format='json',
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('quantity', rejected.data['errors'])
        item.refresh_from_db()
        self.assertEqual(item.quantity, 2)

        reduced = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 1}, format='json',
        )
        self.assertEqual(reduced.status_code, 200)
        self.assertEqual(reduced.data['item']['quantity'], 1)

    def test_lowered_limit_preserves_existing_quantity_and_allows_customer_to_reduce(self):
        self.add_item(quantity=5)
        item = CartItem.objects.get(cart__customer=self.customer)
        self.product.maximum_quantity_per_customer = 3
        self.product.save(update_fields=('maximum_quantity_per_customer',))

        retrieved = self.client.get(self.cart_url)
        serialized_item = retrieved.data['cart']['items'][0]
        self.assertEqual(serialized_item['quantity'], 5)
        self.assertEqual(serialized_item['product']['maximum_quantity_per_customer'], 3)
        self.assertTrue(CartItem.objects.filter(pk=item.pk, quantity=5).exists())

        increased = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 6}, format='json',
        )
        self.assertEqual(increased.status_code, 400)
        reduced = self.client.patch(
            f'{self.items_url}{item.pk}/', {'quantity': 3}, format='json',
        )
        self.assertEqual(reduced.status_code, 200)
        self.assertEqual(reduced.data['item']['quantity'], 3)

    def test_update_quantity_is_absolute_and_recalculates_totals(self):
        self.add_item(quantity=2)
        item = CartItem.objects.get(cart__customer=self.customer)
        self.product.price = Decimal('15.25')
        self.product.save(update_fields=['price'])

        response = self.client.patch(
            f'{self.items_url}{item.id}/', {'quantity': 3}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['item']['unit_price'], '15.25')
        self.assertEqual(response.data['item']['item_subtotal'], '45.75')
        self.assertEqual(response.data['cart']['total'], '45.75')

    def test_update_rejects_quantity_over_stock(self):
        self.add_item(quantity=1)
        item = CartItem.objects.get(cart__customer=self.customer)
        response = self.client.patch(
            f'{self.items_url}{item.id}/', {'quantity': 9}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_remove_item_and_clear_cart(self):
        self.add_item(quantity=2)
        item = CartItem.objects.get(cart__customer=self.customer)
        removed = self.client.delete(f'{self.items_url}{item.id}/')
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(CartItem.objects.filter(pk=item.id).exists())

        self.add_item(quantity=1)
        cleared = self.client.delete(self.cart_url)
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.data['cart']['items'], [])

    def test_customer_cannot_access_another_customers_item(self):
        other_cart = Cart.objects.create(customer=self.other_customer)
        other_item = CartItem.objects.create(
            cart=other_cart, product=self.product, quantity=1,
        )

        response = self.client.patch(
            f'{self.items_url}{other_item.id}/', {'quantity': 2}, format='json',
        )
        self.assertEqual(response.status_code, 404)

    def test_unavailable_products_are_rejected(self):
        unavailable_cases = (
            {'is_published': False},
            {'is_deleted': True},
        )
        for index, fields in enumerate(unavailable_cases, start=1):
            with self.subTest(fields=fields):
                product = Product.objects.create(
                    name=f'Unavailable Product {index}',
                    price=Decimal('20.00'),
                    category=self.category,
                    stock_quantity=4,
                    is_published=True,
                )
                Product.objects.filter(pk=product.pk).update(**fields)
                response = self.add_item(product_id=product.pk)
                self.assertEqual(response.status_code, 400)

        inactive_category = Category.objects.create(name='Inactive Cart Category')
        inactive_product = Product.objects.create(
            name='Inactive Category Product', price=Decimal('10.00'),
            category=inactive_category, stock_quantity=2, is_published=True,
        )
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])
        response = self.add_item(product_id=inactive_product.pk)
        self.assertEqual(response.status_code, 400)

        deleted_category = Category.objects.create(name='Deleted Cart Category')
        deleted_product = Product.objects.create(
            name='Deleted Category Product', price=Decimal('10.00'),
            category=deleted_category, stock_quantity=2, is_published=True,
        )
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )
        response = self.add_item(product_id=deleted_product.pk)
        self.assertEqual(response.status_code, 400)

    def test_out_of_stock_and_invalid_quantities_are_rejected(self):
        self.product.stock_quantity = 0
        self.product.save(update_fields=['stock_quantity'])
        self.assertEqual(self.add_item().status_code, 400)

        self.product.stock_quantity = 8
        self.product.save(update_fields=['stock_quantity'])
        for quantity in (0, -1, 100, 'invalid'):
            with self.subTest(quantity=quantity):
                response = self.add_item(quantity=quantity)
                self.assertEqual(response.status_code, 400)

    def test_unexpected_client_fields_are_rejected(self):
        response = self.add_item(price='0.01', total='0.01')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(CartItem.objects.filter(cart__customer=self.customer).exists())

    def test_product_price_changes_are_reflected_in_retrieved_cart(self):
        self.add_item(quantity=2)
        self.product.price = Decimal('21.00')
        self.product.save(update_fields=['price'])

        response = self.client.get(self.cart_url)
        self.assertEqual(response.data['cart']['items'][0]['item_subtotal'], '42.00')
        self.assertEqual(response.data['cart']['total'], '42.00')

    def test_cart_separates_product_and_offer_discounts_with_post_offer_subtotal(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.offers.models import Offer

        now = timezone.now()
        self.product.price = Decimal('1000.00')
        self.product.discount_percentage = Decimal('10.00')
        self.product.save(update_fields=['price', 'discount_percentage'])

        second_product = Product.objects.create(
            name='No Offer Stool',
            price=Decimal('500.00'),
            discount_percentage=Decimal('20.00'),
            category=self.category,
            stock_quantity=8,
            is_published=True,
        )
        offer = Offer.objects.create(
            name='Cart Chair Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('100.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(self.product)

        self.add_item(product_id=self.product.pk, quantity=2)
        self.add_item(product_id=second_product.pk, quantity=1)

        response = self.client.get(self.cart_url)
        self.assertEqual(response.status_code, 200)
        cart_data = response.data['cart']
        self.assertEqual(cart_data['original_subtotal'], '2500.00')
        self.assertEqual(cart_data['product_discount_total'], '300.00')
        self.assertEqual(cart_data['offer_discount_total'], '200.00')
        self.assertEqual(cart_data['total'], '2000.00')

        first_item, second_item = cart_data['items']
        self.assertEqual(first_item['unit_price'], '800.00')
        self.assertEqual(first_item['final_price'], '800.00')
        self.assertEqual(first_item['offer_discount_total'], '200.00')
        self.assertEqual(first_item['item_subtotal'], '1600.00')
        self.assertEqual(first_item['active_offer']['name'], 'Cart Chair Offer')
        self.assertEqual(first_item['product']['selling_price'], '900.00')
        self.assertEqual(first_item['product']['final_price'], '800.00')
        self.assertEqual(first_item['product']['savings_per_unit'], '100.00')

        self.assertEqual(second_item['unit_price'], '400.00')
        self.assertEqual(second_item['final_price'], '400.00')
        self.assertEqual(second_item['offer_discount_total'], '0.00')
        self.assertIsNone(second_item['active_offer'])
        self.assertEqual(second_item['item_subtotal'], '400.00')

        offer.is_active = False
        offer.save(update_fields=['is_active'])
        refreshed = self.client.get(self.cart_url).data['cart']
        self.assertEqual(refreshed['offer_discount_total'], '0.00')
        self.assertEqual(refreshed['total'], '2200.00')
