from decimal import Decimal
from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db import IntegrityError, models, transaction
from django.db.models.deletion import ProtectedError
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.operations.models import CreateModel
from django.db.migrations.recorder import MigrationRecorder
from django.db.migrations.state import ProjectState
from django.test import TestCase
from rest_framework.test import APIClient

from apps.auth.models import User
from apps.category.models import Category
from apps.products.models import Product
from .models import Wishlist, WishlistItem


class WishlistModelTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='wishlist-customer-one',
            email='wishlist-customer-one@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='wishlist-customer-two',
            email='wishlist-customer-two@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.category = Category.objects.create(name='Wishlist Products')
        self.product = Product.objects.create(
            name='Wishlist Product One',
            price=Decimal('100.00'),
            category=self.category,
        )
        self.other_product = Product.objects.create(
            name='Wishlist Product Two',
            price=Decimal('125.00'),
            category=self.category,
        )

    def test_models_retain_the_existing_catalog_table_names(self):
        self.assertEqual(Wishlist._meta.db_table, 'catalog_wishlist')
        self.assertEqual(WishlistItem._meta.db_table, 'catalog_wishlistitem')

    def test_initial_migration_creates_existing_tables_and_blocks_reversal(self):
        wishlist_migration = import_module('apps.wishlist.migrations.0001_initial')
        create_operations = [
            operation for operation in wishlist_migration.Migration.operations
            if isinstance(operation, CreateModel)
        ]

        self.assertEqual(
            [operation.name for operation in create_operations],
            ['Wishlist', 'WishlistItem'],
        )
        self.assertEqual(
            [operation.options['db_table'] for operation in create_operations],
            ['catalog_wishlist', 'catalog_wishlistitem'],
        )
        self.assertEqual(
            wishlist_migration.Migration.dependencies[0],
            ('catalog', '0002_product_productimage_and_more'),
        )
        with self.assertRaises(IrreversibleError):
            wishlist_migration.reject_reverse(None, None)

    def test_orphaned_catalog_0004_recorder_entry_does_not_break_graph(self):
        legacy_key = ('catalog', '0004_wishlist_wishlistitem')
        recorder = MigrationRecorder(connection)
        recorder.record_applied(*legacy_key)
        try:
            executor = MigrationExecutor(connection)
            loader = executor.loader
            loader.check_consistent_history(connection)

            self.assertNotIn(legacy_key, loader.disk_migrations)
            self.assertIn(('catalog', '0005_product_maximum_quantity_per_customer'), loader.graph.nodes)
            self.assertIn(('wishlist', '0001_initial'), loader.graph.nodes)
            self.assertEqual(
                loader.disk_migrations[('catalog', '0005_product_maximum_quantity_per_customer')].dependencies,
                [('catalog', '0003_cart_cartitem')],
            )
        finally:
            recorder.record_unapplied(*legacy_key)

    def test_wishlist_creation_has_customer_relationship_and_timestamps(self):
        wishlist = Wishlist.objects.create(customer=self.customer)

        self.assertEqual(wishlist.customer, self.customer)
        self.assertEqual(self.customer.wishlist, wishlist)
        self.assertIsNotNone(wishlist.created_at)
        self.assertIsNotNone(wishlist.updated_at)

    def test_customer_can_have_only_one_wishlist(self):
        Wishlist.objects.create(customer=self.customer)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Wishlist.objects.create(customer=self.customer)

    def test_wishlist_can_contain_multiple_items_and_populates_timestamp(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        first_item = WishlistItem.objects.create(
            wishlist=wishlist,
            product=self.product,
        )
        second_item = WishlistItem.objects.create(
            wishlist=wishlist,
            product=self.other_product,
        )

        self.assertEqual(list(wishlist.items.order_by('id')), [first_item, second_item])
        self.assertEqual(first_item.product, self.product)
        self.assertEqual(self.product.wishlist_items.get(), first_item)
        self.assertIsNotNone(first_item.created_at)

    def test_duplicate_product_is_rejected_within_one_wishlist(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                WishlistItem.objects.create(wishlist=wishlist, product=self.product)

    def test_same_product_can_be_saved_to_different_customer_wishlists(self):
        first_wishlist = Wishlist.objects.create(customer=self.customer)
        second_wishlist = Wishlist.objects.create(customer=self.other_customer)

        first_item = WishlistItem.objects.create(
            wishlist=first_wishlist,
            product=self.product,
        )
        second_item = WishlistItem.objects.create(
            wishlist=second_wishlist,
            product=self.product,
        )

        self.assertNotEqual(first_item.pk, second_item.pk)
        self.assertEqual(first_item.product, second_item.product)

    def test_physical_product_deletion_is_protected_while_wishlisted(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        with self.assertRaises(ProtectedError):
            models.Model.delete(self.product)

    def test_deleting_wishlist_cascades_to_its_items(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        WishlistItem.objects.create(wishlist=wishlist, product=self.other_product)

        wishlist.delete()

        self.assertFalse(WishlistItem.objects.filter(wishlist_id=wishlist.pk).exists())

    def test_wishlist_models_do_not_store_price_or_stock(self):
        for model in (Wishlist, WishlistItem):
            with self.subTest(model=model.__name__):
                field_names = {field.name for field in model._meta.fields}
                self.assertTrue({'price', 'stock', 'stock_quantity'}.isdisjoint(field_names))


class WishlistContentTypeMigrationTests(TestCase):
    @staticmethod
    def migration_schema_editor():
        return SimpleNamespace(connection=connection)

    def test_content_type_and_permissions_are_transferred_in_place(self):
        ContentType.objects.filter(
            app_label__in=('catalog', 'wishlist'),
            model__in=('wishlist', 'wishlistitem'),
        ).delete()
        old_content_type = ContentType.objects.create(
            app_label='catalog',
            model='wishlist',
        )
        old_item_content_type = ContentType.objects.create(
            app_label='catalog',
            model='wishlistitem',
        )
        permission = Permission.objects.create(
            name='Can view wishlist',
            content_type=old_content_type,
            codename='view_wishlist',
        )
        migration = import_module('apps.wishlist.migrations.0002_transfer_legacy_content_types')
        schema_editor = self.migration_schema_editor()
        state = ProjectState.from_apps(apps)
        migration.Migration.operations[0].database_forwards(
            'wishlist',
            schema_editor,
            state,
            state,
        )

        # Query fresh rows so the assertions verify database state rather than
        # stale ContentType instances left unchanged by QuerySet.update().
        transferred = dict(
            ContentType.objects.filter(
                pk__in=(old_content_type.pk, old_item_content_type.pk)
            ).values_list('pk', 'app_label')
        )
        self.assertEqual(transferred[old_content_type.pk], 'wishlist')
        self.assertEqual(transferred[old_item_content_type.pk], 'wishlist')
        self.assertEqual(
            Permission.objects.get(pk=permission.pk).content_type_id,
            old_content_type.pk,
        )
        with self.assertRaises(IrreversibleError):
            migration.reject_reverse(apps, schema_editor)

    def test_content_type_collision_fails_without_merging_records(self):
        ContentType.objects.filter(
            app_label__in=('catalog', 'wishlist'),
            model__in=('wishlist', 'wishlistitem'),
        ).delete()
        old_content_type = ContentType.objects.create(app_label='catalog', model='wishlist')
        new_content_type = ContentType.objects.create(app_label='wishlist', model='wishlist')
        migration = import_module('apps.wishlist.migrations.0002_transfer_legacy_content_types')

        with self.assertRaises(RuntimeError):
            migration.move_wishlist_content_types(apps, self.migration_schema_editor())

        self.assertTrue(ContentType.objects.filter(pk=old_content_type.pk, app_label='catalog').exists())
        self.assertTrue(ContentType.objects.filter(pk=new_content_type.pk, app_label='wishlist').exists())


class WishlistAPITests(TestCase):
    wishlist_url = '/api/wishlist/'
    items_url = '/api/wishlist/items/'

    def setUp(self):
        self.customer = User.objects.create_user(
            username='wishlist-api-customer',
            email='wishlist-api-customer@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='wishlist-api-other',
            email='wishlist-api-other@example.com',
            password='CustomerPassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='wishlist-api-admin',
            email='wishlist-api-admin@example.com',
            password='AdminPassword123!',
            role='admin',
        )
        self.category = Category.objects.create(name='Wishlist API Category')
        self.product = Product.objects.create(
            name='Wishlist API Product',
            price=Decimal('45.50'),
            category=self.category,
            stock_quantity=3,
            is_published=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    def add_item(self, payload=None):
        return self.client.post(
            self.items_url,
            payload if payload is not None else {'product_id': self.product.pk},
            format='json',
        )

    def test_anonymous_users_cannot_access_wishlist_endpoints(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        self.client.force_authenticate(user=None)

        self.assertEqual(self.client.get(self.wishlist_url).status_code, 401)
        self.assertEqual(self.add_item().status_code, 401)
        self.assertEqual(self.client.delete(f'{self.items_url}{item.pk}/').status_code, 401)

    def test_admin_users_cannot_access_customer_wishlist_endpoints(self):
        self.client.force_authenticate(self.admin)

        self.assertEqual(self.client.get(self.wishlist_url).status_code, 403)
        self.assertEqual(self.add_item().status_code, 403)

    def test_blocked_and_inactive_customers_cannot_access_wishlist(self):
        for field, value in (('is_blocked', True), ('is_active', False)):
            with self.subTest(field=field):
                user = User.objects.create_user(
                    username=f'wishlist-{field}',
                    email=f'wishlist-{field}@example.com',
                    password='CustomerPassword123!',
                    role='customer',
                    **{field: value},
                )
                self.client.force_authenticate(user)
                self.assertEqual(self.client.get(self.wishlist_url).status_code, 403)

    def test_get_creates_empty_wishlist_for_current_customer(self):
        response = self.client.get(self.wishlist_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['wishlist']['items'], [])
        self.assertEqual(Wishlist.objects.get(customer=self.customer).pk, response.data['wishlist']['id'])

    def test_get_returns_only_the_authenticated_customers_items_newest_first(self):
        customer_wishlist = Wishlist.objects.create(customer=self.customer)
        other_wishlist = Wishlist.objects.create(customer=self.other_customer)
        older = WishlistItem.objects.create(wishlist=customer_wishlist, product=self.product)
        second_product = Product.objects.create(
            name='Wishlist API Second Product',
            price=Decimal('79.00'),
            category=self.category,
            is_published=True,
        )
        newer = WishlistItem.objects.create(wishlist=customer_wishlist, product=second_product)
        WishlistItem.objects.create(wishlist=other_wishlist, product=self.product)

        response = self.client.get(self.wishlist_url)

        self.assertEqual(response.status_code, 200)
        items = response.data['wishlist']['items']
        self.assertEqual([item['id'] for item in items], [newer.pk, older.pk])
        self.assertEqual(
            [item['product_id'] for item in items],
            [second_product.pk, self.product.pk],
        )

    def test_post_adds_eligible_product_with_authoritative_customer_safe_data(self):
        response = self.add_item({'product_id': self.product.pk})

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['item']['product_id'], self.product.pk)
        self.assertEqual(response.data['item']['availability'], 'in_stock')
        self.assertEqual(response.data['item']['product']['price'], '45.50')
        self.assertEqual(
            response.data['item']['product']['category'],
            {
                'id': self.category.pk,
                'name': self.category.name,
                'slug': self.category.slug,
            },
        )
        self.assertNotIn('stock_quantity', response.data['item']['product'])
        self.assertNotIn('is_deleted', response.data['item']['product'])
        self.assertNotIn('price', self.client.get(self.wishlist_url).data['wishlist'])
        self.assertEqual(WishlistItem.objects.count(), 1)

    def test_post_allows_out_of_stock_product(self):
        self.product.stock_quantity = 0
        self.product.save(update_fields=['stock_quantity'])

        response = self.add_item()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['item']['availability'], 'out_of_stock')
        self.assertEqual(response.data['item']['product']['id'], self.product.pk)

    def test_wishlist_availability_uses_available_stock(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        WishlistItem.objects.create(wishlist=wishlist, product=self.product)
        Product._base_manager.filter(pk=self.product.pk).update(
            stock_quantity=5,
            quarantined_quantity=4,
            non_saleable_quantity=1,
        )

        response = self.client.get(self.wishlist_url)
        item = response.data['wishlist']['items'][0]
        self.assertEqual(item['availability'], 'out_of_stock')
        self.assertEqual(item['product']['availability'], 'out_of_stock')

    def test_post_rejects_unpublished_and_soft_deleted_products(self):
        unpublished = Product.objects.create(
            name='Wishlist Unpublished Product',
            price=Decimal('20.00'),
            category=self.category,
            is_published=False,
        )
        deleted = Product.objects.create(
            name='Wishlist Deleted Product',
            price=Decimal('21.00'),
            category=self.category,
            is_published=True,
        )
        Product.objects.filter(pk=deleted.pk).update(is_deleted=True)

        for product in (unpublished, deleted):
            with self.subTest(product=product.name):
                response = self.add_item({'product_id': product.pk})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(WishlistItem.objects.exists())

    def test_post_rejects_products_in_inactive_or_soft_deleted_categories(self):
        inactive_category = Category.objects.create(name='Wishlist Inactive Category')
        inactive_product = Product.objects.create(
            name='Wishlist Inactive Category Product',
            price=Decimal('15.00'),
            category=inactive_category,
            is_published=True,
        )
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])

        deleted_category = Category.objects.create(name='Wishlist Deleted Category')
        deleted_product = Product.objects.create(
            name='Wishlist Deleted Category Product',
            price=Decimal('16.00'),
            category=deleted_category,
            is_published=True,
        )
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )

        for product in (inactive_product, deleted_product):
            with self.subTest(product=product.name):
                response = self.add_item({'product_id': product.pk})
                self.assertEqual(response.status_code, 400)
        self.assertFalse(WishlistItem.objects.exists())

    def test_post_validates_missing_malformed_and_nonexistent_product_ids(self):
        for payload in ({}, {'product_id': 'invalid'}, {'product_id': 999999}):
            with self.subTest(payload=payload):
                response = self.add_item(payload)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.data['success'])

    def test_post_rejects_client_supplied_product_information(self):
        response = self.add_item({'product_id': self.product.pk, 'price': '0.01'})

        self.assertEqual(response.status_code, 400)
        self.assertFalse(WishlistItem.objects.exists())

    def test_duplicate_post_is_idempotent(self):
        first = self.add_item()
        second = self.add_item()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.data['success'])
        self.assertIn('already', second.data['message'].lower())
        self.assertEqual(WishlistItem.objects.count(), 1)

    def test_delete_removes_an_owned_item(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        response = self.client.delete(f'{self.items_url}{item.pk}/')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertFalse(WishlistItem.objects.filter(pk=item.pk).exists())

    def test_customer_cannot_delete_another_customers_item(self):
        wishlist = Wishlist.objects.create(customer=self.other_customer)
        item = WishlistItem.objects.create(wishlist=wishlist, product=self.product)

        response = self.client.delete(f'{self.items_url}{item.pk}/')

        self.assertEqual(response.status_code, 404)
        self.assertTrue(WishlistItem.objects.filter(pk=item.pk).exists())

    def test_delete_returns_not_found_for_unknown_item(self):
        response = self.client.delete(f'{self.items_url}999999/')

        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.data['success'])

    def test_get_marks_unavailable_products_without_exposing_product_details(self):
        wishlist = Wishlist.objects.create(customer=self.customer)
        unpublished = Product.objects.create(
            name='Wishlist Hidden Unpublished',
            price=Decimal('30.00'),
            category=self.category,
            is_published=False,
        )
        soft_deleted = Product.objects.create(
            name='Wishlist Hidden Deleted',
            price=Decimal('31.00'),
            category=self.category,
            is_published=True,
        )
        Product.objects.filter(pk=soft_deleted.pk).update(is_deleted=True)
        inactive_category = Category.objects.create(name='Wishlist Hidden Inactive')
        inactive = Product.objects.create(
            name='Wishlist Hidden Inactive Product',
            price=Decimal('32.00'),
            category=inactive_category,
            is_published=True,
        )
        inactive_category.is_active = False
        inactive_category.save(update_fields=['is_active'])
        deleted_category = Category.objects.create(name='Wishlist Hidden Deleted Category')
        deleted_category_product = Product.objects.create(
            name='Wishlist Hidden Deleted Category Product',
            price=Decimal('33.00'),
            category=deleted_category,
            is_published=True,
        )
        Category._base_manager.filter(pk=deleted_category.pk).update(
            is_deleted=True,
            is_active=False,
        )
        items = [
            WishlistItem.objects.create(wishlist=wishlist, product=product)
            for product in (unpublished, soft_deleted, inactive, deleted_category_product)
        ]

        response = self.client.get(self.wishlist_url)

        self.assertEqual(response.status_code, 200)
        by_id = {item['id']: item for item in response.data['wishlist']['items']}
        for item in items:
            self.assertEqual(by_id[item.pk]['availability'], 'unavailable')
            self.assertIsNone(by_id[item.pk]['product'])
            self.assertEqual(by_id[item.pk]['product_id'], item.product_id)
