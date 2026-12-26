from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.auth.models import User
from apps.category.models import Category
from apps.products.models import Product


class CustomerCategoryListingAPITests(TestCase):
    url = '/api/products/categories/'

    def setUp(self):
        self.client = APIClient()

    def make_visible_product(self, category, name):
        return Product.objects.create(
            name=name,
            price=Decimal('120.00'),
            category=category,
            stock_quantity=1,
            is_published=True,
        )

    def test_anonymous_request_returns_customer_visible_active_categories(self):
        zulu = Category.objects.create(name='Zulu')
        alpha = Category.objects.create(name='Alpha')
        inactive = Category.objects.create(name='Inactive')
        deleted = Category.objects.create(name='Deleted')
        no_available_products = Category.objects.create(name='Coming Soon')
        restricted_only = Category.objects.create(name='Restricted Inventory')

        self.make_visible_product(zulu, 'Zulu Chair')
        self.make_visible_product(alpha, 'Alpha Table')
        self.make_visible_product(inactive, 'Inactive Chair')
        deleted_product = self.make_visible_product(deleted, 'Deleted Chair')
        inactive.is_active = False
        inactive.save(update_fields=['is_active'])
        deleted_product.delete()
        deleted.delete()
        Product.objects.create(
            name='Unpublished Chair', price=Decimal('90.00'),
            category=no_available_products, stock_quantity=4, is_published=False,
        )
        Product.objects.create(
            name='Out of Stock Chair', price=Decimal('80.00'),
            category=no_available_products, stock_quantity=0, is_published=True,
        )
        restricted_product = Product.objects.create(
            name='Restricted Chair', price=Decimal('110.00'),
            category=restricted_only, stock_quantity=3, is_published=True,
        )
        Product._base_manager.filter(pk=restricted_product.pk).update(quarantined_quantity=3)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(
            response.data['categories'],
            [
                {'id': alpha.id, 'name': 'Alpha', 'slug': 'alpha'},
                {'id': zulu.id, 'name': 'Zulu', 'slug': 'zulu'},
            ],
        )
        for category_data in response.data['categories']:
            self.assertEqual(set(category_data), {'id', 'name', 'slug'})

    def test_authenticated_customer_can_access_public_categories(self):
        customer = User.objects.create_user(
            username='public-category-customer',
            email='public-category-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        category = Category.objects.create(name='Dining')
        self.make_visible_product(category, 'Dining Table')
        self.client.force_authenticate(user=customer)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['categories'][0]['id'], category.id)

    def test_admin_category_api_remains_available_with_its_existing_contract(self):
        admin = User.objects.create_user(
            username='public-category-admin',
            email='public-category-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.client.force_authenticate(user=admin)

        response = self.client.get('/api/admin/categories/')

        self.assertEqual(response.status_code, 200)
        self.assertIn('count', response.data)
        self.assertIn('categories', response.data)


class AdminCategoryAPITests(TestCase):
    list_url = '/api/admin/categories/'

    def setUp(self):
        self.admin = User.objects.create_user(
            username='category-api-admin',
            email='category-api-admin@example.com',
            password='AdminPassword123!',
            role='admin',
            is_active=True,
        )
        self.customer = User.objects.create_user(
            username='category-api-customer',
            email='category-api-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
            is_active=True,
        )
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.customer_client = APIClient()
        self.customer_client.force_authenticate(user=self.customer)

    def test_unauthenticated_requests_are_denied_for_collection_and_detail(self):
        category = Category.objects.create(name='Living Room')
        client = APIClient()
        detail_url = f'{self.list_url}{category.id}/'

        responses = [
            client.get(self.list_url),
            client.post(self.list_url, {'name': 'Bedroom'}, format='json'),
            client.get(detail_url),
            client.patch(detail_url, {'name': 'Bedroom'}, format='json'),
            client.delete(detail_url),
        ]

        self.assertEqual([response.status_code for response in responses], [401] * 5)

    def test_customer_cannot_access_admin_category_apis(self):
        category = Category.objects.create(name='Living Room')

        list_response = self.customer_client.get(self.list_url)
        create_response = self.customer_client.post(
            self.list_url,
            {'name': 'Bedroom'},
            format='json',
        )
        detail_response = self.customer_client.get(f'{self.list_url}{category.id}/')

        self.assertEqual(list_response.status_code, 403)
        self.assertEqual(create_response.status_code, 403)
        self.assertEqual(detail_response.status_code, 403)

    def test_blocked_admin_cannot_access_admin_category_apis(self):
        self.admin.is_blocked = True
        self.admin.save(update_fields=['is_blocked'])

        response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 403)

    def test_active_admin_can_create_category(self):
        response = self.admin_client.post(
            self.list_url,
            {'name': '  Living Room  ', 'description': 'Living room furniture.'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['category']['name'], 'Living Room')
        self.assertEqual(response.data['category']['slug'], 'living-room')
        self.assertFalse(response.data['category']['is_deleted'])

    def test_list_includes_inactive_but_excludes_soft_deleted_categories(self):
        active = Category.objects.create(name='Active Category')
        inactive = Category.objects.create(name='Inactive Category', is_active=False)
        deleted = Category.objects.create(name='Deleted Category')
        deleted.delete()

        response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['count'], 2)
        returned_ids = [item['id'] for item in response.data['categories']]
        self.assertIn(active.id, returned_ids)
        self.assertIn(inactive.id, returned_ids)
        self.assertNotIn(deleted.id, returned_ids)

    def test_search_matches_exact_case_insensitive_and_partial_names(self):
        category = Category.objects.create(name='Living Room Furniture')

        for term in ('Living Room Furniture', 'living room furniture', 'ving Room'):
            with self.subTest(search=term):
                response = self.admin_client.get(self.list_url, {'search': term})

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['count'], 1)
                self.assertEqual(response.data['categories'][0]['id'], category.id)

    def test_search_with_no_matches_returns_empty_result(self):
        Category.objects.create(name='Dining Room')

        response = self.admin_client.get(self.list_url, {'search': 'outdoor'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 0)
        self.assertEqual(response.data['categories'], [])

    def test_empty_search_returns_all_non_deleted_including_inactive(self):
        active = Category.objects.create(name='Active Living')
        inactive = Category.objects.create(name='Inactive Living', is_active=False)
        deleted = Category.objects.create(name='Deleted Living')
        deleted.delete()

        for term in ('', '   '):
            with self.subTest(search=term):
                response = self.admin_client.get(self.list_url, {'search': term})

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['count'], 2)
                result_ids = {item['id'] for item in response.data['categories']}
                self.assertEqual(result_ids, {active.id, inactive.id})
                self.assertNotIn(deleted.id, result_ids)

    def test_search_never_includes_soft_deleted_categories(self):
        visible = Category.objects.create(name='Living Room')
        deleted = Category.objects.create(name='Living Room Archive')
        deleted.delete()

        response = self.admin_client.get(self.list_url, {'search': 'living'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['categories'][0]['id'], visible.id)

    def test_search_preserves_pagination_and_newest_first_ordering(self):
        categories = [
            Category.objects.create(name=f'Living Room {index}')
            for index in range(3)
        ]
        Category.objects.create(name='Bedroom')
        expected_ids = sorted((item.id for item in categories), reverse=True)

        first_page = self.admin_client.get(
            self.list_url,
            {'search': 'living', 'page': 1, 'page_size': 2},
        )
        second_page = self.admin_client.get(
            self.list_url,
            {'search': 'living', 'page': 2, 'page_size': 2},
        )

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.data['count'], 3)
        self.assertEqual(first_page.data['page'], 1)
        self.assertEqual(first_page.data['page_size'], 2)
        self.assertEqual(
            [item['id'] for item in first_page.data['categories']],
            expected_ids[:2],
        )
        self.assertEqual(second_page.data['count'], 3)
        self.assertEqual(second_page.data['page'], 2)
        self.assertEqual(
            [item['id'] for item in second_page.data['categories']],
            expected_ids[2:],
        )

    def test_list_paginates_and_orders_by_created_at_then_id(self):
        categories = [
            Category.objects.create(name=f'Category {index}')
            for index in range(12)
        ]
        tie_timestamp = timezone.now()
        Category.objects.filter(id__in=[item.id for item in categories]).update(
            created_at=tie_timestamp,
        )
        expected_ids = sorted((item.id for item in categories), reverse=True)

        first_page = self.admin_client.get(self.list_url, {'page_size': 5})
        second_page = self.admin_client.get(
            self.list_url,
            {'page': 2, 'page_size': 5},
        )
        last_page = self.admin_client.get(
            self.list_url,
            {'page': 3, 'page_size': 5},
        )

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.data['count'], 12)
        self.assertEqual(first_page.data['page'], 1)
        self.assertEqual(first_page.data['page_size'], 5)
        self.assertEqual(first_page.data['total_pages'], 3)
        self.assertIsNone(first_page.data['previous'])
        self.assertIsNotNone(first_page.data['next'])
        self.assertEqual(
            [item['id'] for item in first_page.data['categories']],
            expected_ids[:5],
        )
        self.assertEqual(
            [item['id'] for item in second_page.data['categories']],
            expected_ids[5:10],
        )
        self.assertEqual(len(last_page.data['categories']), 2)
        self.assertIsNotNone(last_page.data['previous'])
        self.assertIsNone(last_page.data['next'])

    def test_page_size_is_capped_at_one_hundred(self):
        for index in range(101):
            Category.objects.create(name=f'Page cap category {index}')

        response = self.admin_client.get(self.list_url, {'page_size': 1000})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 101)
        self.assertEqual(response.data['page_size'], 100)
        self.assertEqual(len(response.data['categories']), 100)

    def test_detail_retrieves_category_and_patch_allows_current_name(self):
        category = Category.objects.create(name='Living Room')
        detail_url = f'{self.list_url}{category.id}/'

        detail_response = self.admin_client.get(detail_url)
        update_response = self.admin_client.patch(
            detail_url,
            {'name': ' living room ', 'description': 'Updated description.'},
            format='json',
        )

        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.data['category']['id'], category.id)
        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(update_response.data['category']['name'], 'living room')
        self.assertEqual(
            update_response.data['category']['description'],
            'Updated description.',
        )

    def test_patch_name_change_regenerates_category_slug(self):
        category = Category.objects.create(name='Living Room')

        response = self.admin_client.patch(
            f'{self.list_url}{category.id}/',
            {'name': 'Modern Living Room'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['category']['name'], 'Modern Living Room')
        self.assertEqual(response.data['category']['slug'], 'modern-living-room')

    def test_admin_can_activate_and_deactivate_category_without_changing_product_data(self):
        category = Category.objects.create(name='Status Category')
        product = Product.objects.create(
            name='Status Category Product',
            price=Decimal('125.00'),
            category=category,
            stock_quantity=7,
            is_published=True,
        )
        detail_url = f'{self.list_url}{category.pk}/'

        deactivated = self.admin_client.patch(
            detail_url,
            {'is_active': False},
            format='json',
        )
        product.refresh_from_db()
        category.refresh_from_db()
        self.assertEqual(deactivated.status_code, 200)
        self.assertFalse(deactivated.data['category']['is_active'])
        self.assertFalse(category.is_deleted)
        self.assertTrue(product.is_published)
        self.assertEqual(product.stock_quantity, 7)

        activated = self.admin_client.patch(
            detail_url,
            {'is_active': True},
            format='json',
        )
        category.refresh_from_db()
        self.assertEqual(activated.status_code, 200)
        self.assertTrue(category.is_active)
        self.assertFalse(category.is_deleted)

    def test_category_status_patch_is_admin_only_and_validates_boolean(self):
        category = Category.objects.create(name='Status Permission Category')
        detail_url = f'{self.list_url}{category.pk}/'

        anonymous = APIClient().patch(
            detail_url,
            {'is_active': False},
            format='json',
        )
        customer = self.customer_client.patch(
            detail_url,
            {'is_active': False},
            format='json',
        )
        invalid = self.admin_client.patch(
            detail_url,
            {'is_active': 'sometimes'},
            format='json',
        )

        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(customer.status_code, 403)
        self.assertEqual(invalid.status_code, 400)
        category.refresh_from_db()
        self.assertTrue(category.is_active)

    def test_category_status_controls_customer_visibility_and_reactivation(self):
        category = Category.objects.create(name='Visibility Category')
        product = Product.objects.create(
            name='Visibility Category Product',
            price=Decimal('250.00'),
            category=category,
            stock_quantity=4,
            is_published=True,
        )
        related = Product.objects.create(
            name='Related Visibility Product',
            price=Decimal('80.00'),
            category=category,
            stock_quantity=3,
            is_published=True,
        )
        unpublished = Product.objects.create(
            name='Unpublished Visibility Product',
            price=Decimal('75.00'),
            category=category,
            stock_quantity=4,
            is_published=False,
        )
        self.customer_client.post(
            '/api/cart/items/',
            {'product_id': product.pk, 'quantity': 1},
            format='json',
        )
        self.customer_client.post(
            '/api/wishlist/items/',
            {'product_id': product.pk},
            format='json',
        )
        admin_category_url = f'{self.list_url}{category.pk}/'
        product_list_url = '/api/products/'
        product_detail_url = f'{product_list_url}{product.slug}/'
        category_list_url = '/api/products/categories/'

        deactivated = self.admin_client.patch(
            admin_category_url,
            {'is_active': False},
            format='json',
        )
        self.assertEqual(deactivated.status_code, 200)
        product.refresh_from_db()
        unpublished.refresh_from_db()
        self.assertTrue(product.is_published)
        self.assertEqual(product.stock_quantity, 4)
        self.assertFalse(unpublished.is_published)

        listing = self.customer_client.get(product_list_url)
        search = self.customer_client.get(product_list_url, {'search': 'Visibility Category Product'})
        detail = self.customer_client.get(product_detail_url)
        categories = self.customer_client.get(category_list_url)
        cart = self.customer_client.get('/api/cart/')
        cart_add = self.customer_client.post(
            '/api/cart/items/',
            {'product_id': product.pk, 'quantity': 1},
            format='json',
        )
        wishlist = self.customer_client.get('/api/wishlist/')
        wishlist_add = self.customer_client.post(
            '/api/wishlist/items/',
            {'product_id': product.pk},
            format='json',
        )
        admin_products = self.admin_client.get(
            '/api/admin/products/',
            {'search': 'Visibility Category Product'},
        )

        self.assertNotIn(product.pk, {item['id'] for item in listing.data['products']})
        self.assertEqual(search.data['count'], 0)
        self.assertEqual(detail.status_code, 404)
        self.assertNotIn(category.pk, {item['id'] for item in categories.data['categories']})
        self.assertIsNone(cart.data['cart']['items'][0]['product'])
        self.assertIsNone(cart.data['cart']['items'][0]['unit_price'])
        self.assertIsNone(cart.data['cart']['items'][0]['item_subtotal'])
        self.assertEqual(cart.data['cart']['total'], '0.00')
        self.assertEqual(cart_add.status_code, 400)
        self.assertEqual(wishlist.data['wishlist']['items'][0]['availability'], 'unavailable')
        self.assertIsNone(wishlist.data['wishlist']['items'][0]['product'])
        self.assertEqual(wishlist_add.status_code, 400)
        self.assertEqual(admin_products.status_code, 200)
        self.assertEqual(admin_products.data['count'], 1)
        self.assertEqual(admin_products.data['products'][0]['id'], product.pk)

        activated = self.admin_client.patch(
            admin_category_url,
            {'is_active': True},
            format='json',
        )
        visible_products = self.customer_client.get(
            product_list_url,
            {'search': 'Visibility Category Product'},
        )
        visible_detail = self.customer_client.get(product_detail_url)
        visible_categories = self.customer_client.get(category_list_url)
        visible_cart = self.customer_client.get('/api/cart/')
        visible_wishlist = self.customer_client.get('/api/wishlist/')

        self.assertEqual(activated.status_code, 200)
        self.assertEqual(visible_products.data['count'], 1)
        self.assertEqual(visible_detail.status_code, 200)
        self.assertEqual(
            [item['id'] for item in visible_detail.data['related_products']],
            [related.pk],
        )
        self.assertIn(category.pk, {item['id'] for item in visible_categories.data['categories']})
        self.assertIsNotNone(visible_cart.data['cart']['items'][0]['product'])
        self.assertEqual(visible_wishlist.data['wishlist']['items'][0]['availability'], 'in_stock')
        self.assertIsNotNone(visible_wishlist.data['wishlist']['items'][0]['product'])
        self.assertFalse(Product.objects.get(pk=unpublished.pk).is_published)

    def test_duplicate_category_names_are_rejected_case_insensitively(self):
        Category.objects.create(name='Furniture')

        response = self.admin_client.post(
            self.list_url,
            {'name': 'fUrNiTuRe', 'slug': 'different-slug'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.data['success'])
        self.assertIn('name', response.data['errors'])

    def test_blank_names_are_rejected(self):
        for name in ('', '   '):
            with self.subTest(name=name):
                response = self.admin_client.post(
                    self.list_url,
                    {'name': name},
                    format='json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.data['success'])
                self.assertIn('name', response.data['errors'])

    def test_slug_conflict_is_rejected_even_when_original_category_is_deleted(self):
        original = Category.objects.create(name='Bedroom', slug='bedroom-furniture')
        original.delete()

        response = self.admin_client.post(
            self.list_url,
            {'name': 'Guest Bedroom', 'slug': 'bedroom-furniture'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.data['success'])
        self.assertIn('slug', response.data['errors'])

    def test_protected_fields_cannot_be_changed_by_api(self):
        category = Category.objects.create(name='Living Room')

        create_response = self.admin_client.post(
            self.list_url,
            {'name': 'Bedroom', 'is_deleted': True},
            format='json',
        )
        update_response = self.admin_client.patch(
            f'{self.list_url}{category.id}/',
            {'is_deleted': True},
            format='json',
        )

        self.assertEqual(create_response.status_code, 400)
        self.assertIn('is_deleted', create_response.data['errors'])
        self.assertEqual(update_response.status_code, 400)
        self.assertIn('is_deleted', update_response.data['errors'])
        category.refresh_from_db()
        self.assertFalse(category.is_deleted)

    def test_delete_soft_deletes_and_deleted_category_is_not_retrievable(self):
        category = Category.objects.create(name='Dining Room')
        detail_url = f'{self.list_url}{category.id}/'

        response = self.admin_client.delete(detail_url)
        category.refresh_from_db()
        repeated_delete = self.admin_client.delete(detail_url)
        detail_response = self.admin_client.get(detail_url)
        list_response = self.admin_client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertTrue(category.is_deleted)
        self.assertFalse(category.is_active)
        self.assertTrue(Category.objects.filter(pk=category.pk).exists())
        self.assertEqual(repeated_delete.status_code, 404)
        self.assertEqual(detail_response.status_code, 404)
        self.assertEqual(detail_response.data['message'], 'Category not found.')
        self.assertEqual(list_response.data['count'], 0)

    def test_delete_returns_validation_error_when_products_depend_on_category(self):
        category = Category.objects.create(name='Dependent Category')
        Product.objects.create(
            name='Dependent Product',
            price=Decimal('150.00'),
            category=category,
            is_published=False,
        )

        response = self.admin_client.delete(f'{self.list_url}{category.id}/')
        category.refresh_from_db()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.data['success'])
        self.assertEqual(
            response.data['message'],
            'A category cannot be deleted while non-deleted products depend on it.',
        )
        self.assertIn('category', response.data['errors'])
        self.assertFalse(category.is_deleted)
        self.assertTrue(category.is_active)
