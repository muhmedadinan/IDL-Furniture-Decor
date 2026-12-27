import re

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def reject_reverse(apps, schema_editor):
    raise IrreversibleError(
        'Reversing Cart ownership could drop existing Cart tables and data.'
    )


class AdoptOrCreateCartTables(migrations.operations.base.Operation):
    """Adopt a validated legacy schema or create both Cart tables when fresh."""

    reduces_to_sql = True
    reversible = False

    def state_forwards(self, app_label, state):
        self._cart_model_operation().state_forwards(app_label, state)
        self._cart_item_model_operation().state_forwards(app_label, state)

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        connection = schema_editor.connection
        if connection.vendor != 'postgresql':
            raise RuntimeError('Cart schema adoption requires PostgreSQL introspection.')

        cart_model = to_state.apps.get_model('cart', 'Cart')
        item_model = to_state.apps.get_model('cart', 'CartItem')
        tables = set(connection.introspection.table_names())
        cart_exists = cart_model._meta.db_table in tables
        item_exists = item_model._meta.db_table in tables

        if cart_exists != item_exists:
            raise RuntimeError(
                'Cart schema is partial: catalog_cart and catalog_cartitem must '
                'either both exist or both be absent.'
            )
        if cart_exists:
            _validate_existing_cart_schema(connection, cart_model, item_model)
            return

        schema_editor.create_model(cart_model)
        schema_editor.create_model(item_model)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        raise IrreversibleError(
            'Cart tables and data are preserved; this migration cannot be reversed.'
        )

    def describe(self):
        return 'Adopt validated Cart tables or create them on a fresh database'

    def deconstruct(self):
        return ('apps.cart.migrations.0001_initial.AdoptOrCreateCartTables', [], {})

    @staticmethod
    def _cart_model_operation():
        return migrations.CreateModel(
            name='Cart',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('customer', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='cart', to=settings.AUTH_USER_MODEL)),
            ],
            options={'db_table': 'catalog_cart'},
        )

    @staticmethod
    def _cart_item_model_operation():
        return migrations.CreateModel(
            name='CartItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('quantity', models.PositiveIntegerField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('cart', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='cart.cart')),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='cart_items', to='catalog.product')),
            ],
            options={
                'db_table': 'catalog_cartitem',
                'constraints': [
                    models.UniqueConstraint(fields=('cart', 'product'), name='catalog_cartitem_cart_product_uniq'),
                    models.CheckConstraint(condition=models.Q(('quantity__gt', 0)), name='catalog_cartitem_quantity_positive'),
                ],
            },
        )


def _validate_existing_cart_schema(connection, cart_model, item_model):
    introspection = connection.introspection
    expected = (cart_model, item_model)
    expected_indexes = {
        'catalog_cartitem_cart_id_fa38cf8d': ['cart_id'],
        'catalog_cartitem_product_id_4f21e3b4': ['product_id'],
    }
    expected_tables = {model._meta.db_table for model in expected}
    actual_tables = set(introspection.table_names())
    if not expected_tables.issubset(actual_tables):
        raise RuntimeError('Cart tables disappeared during schema validation.')

    for model in expected:
        table = model._meta.db_table
        with connection.cursor() as cursor:
            description = introspection.get_table_description(cursor, table)
            constraints = introspection.get_constraints(cursor, table)

        actual_columns = {column.name: column for column in description}
        model_fields = [field for field in model._meta.local_fields if field.column]
        expected_columns = {field.column for field in model_fields}
        if actual_columns.keys() != expected_columns:
            raise RuntimeError(
                f'{table} columns do not match Cart migration state: '
                f'expected {sorted(expected_columns)}, got {sorted(actual_columns)}.'
            )

        for field in model_fields:
            column = actual_columns[field.column]
            target_field = field.target_field if field.is_relation else field
            actual_type = introspection.get_field_type(column.type_code, column)
            expected_type = target_field.get_internal_type()
            compatible_types = {
                'AutoField': {'IntegerField'},
                'BigAutoField': {'BigIntegerField'},
                'PositiveIntegerField': {'IntegerField'},
                'SmallAutoField': {'SmallIntegerField'},
            }
            type_matches = actual_type == expected_type or actual_type in compatible_types.get(
                expected_type, set(),
            )
            if not type_matches:
                raise RuntimeError(
                    f'{table}.{field.column} has type {actual_type}; expected '
                    f'{expected_type}.'
                )
            if column.null_ok != field.null:
                raise RuntimeError(
                    f'{table}.{field.column} nullability does not match Cart migration state.'
                )

        primary_keys = [name for name, data in constraints.items() if data.get('primary_key')]
        if len(primary_keys) != 1 or constraints[primary_keys[0]].get('columns') != ['id']:
            raise RuntimeError(f'{table} must have exactly one primary key on id.')

        foreign_keys = [data for data in constraints.values() if data.get('foreign_key')]
        relational_fields = [field for field in model_fields if field.is_relation]
        if len(foreign_keys) != len(relational_fields):
            raise RuntimeError(f'{table} has unexpected or missing foreign-key constraints.')
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT constraint_row.confdeltype '
                'FROM pg_constraint AS constraint_row '
                'JOIN pg_class AS relation ON relation.oid = constraint_row.conrelid '
                'JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace '
                'WHERE namespace.nspname = current_schema() '
                'AND relation.relname = %s AND constraint_row.contype = %s',
                [table, 'f'],
            )
            foreign_key_delete_rules = [row[0] for row in cursor.fetchall()]
        if len(foreign_key_delete_rules) != len(relational_fields) or any(
            delete_rule != 'a' for delete_rule in foreign_key_delete_rules
        ):
            raise RuntimeError(
                f'{table} foreign-key delete rules must match PostgreSQL NO ACTION.'
            )
        for field in model_fields:
            if not field.is_relation:
                continue
            matches = [
                data for data in constraints.values()
                if data.get('foreign_key') == (
                    field.remote_field.model._meta.db_table,
                    field.target_field.column,
                ) and data.get('columns') == [field.column]
            ]
            if len(matches) != 1:
                raise RuntimeError(
                    f'{table}.{field.column} must have exactly one foreign key to '
                    f'{field.remote_field.model._meta.db_table}.{field.target_field.column}.'
                )

        if model is cart_model:
            unique = [
                data for data in constraints.values()
                if data.get('unique') and not data.get('primary_key')
            ]
            if (
                len(unique) != 1
                or unique[0].get('columns') != ['customer_id']
                or 'catalog_cart_customer_id_key' not in constraints
            ):
                raise RuntimeError('catalog_cart must uniquely constrain customer_id.')
            if any(data.get('check') for data in constraints.values()):
                raise RuntimeError('catalog_cart has unexpected check constraints.')
            ordinary_indexes = {
                name for name, data in constraints.items()
                if data.get('index') and not data.get('unique') and not data.get('primary_key')
            }
            if ordinary_indexes:
                raise RuntimeError('catalog_cart has unexpected indexes.')
        else:
            unique = [
                data for data in constraints.values()
                if data.get('unique') and not data.get('primary_key')
            ]
            cart_product_unique = constraints.get('catalog_cartitem_cart_product_uniq', {})
            if (
                len(unique) != 1
                or not cart_product_unique.get('unique')
                or cart_product_unique.get('primary_key')
                or cart_product_unique.get('columns') != ['cart_id', 'product_id']
            ):
                raise RuntimeError('catalog_cartitem is missing its cart/product unique constraint.')
            check_constraints = {
                name: data for name, data in constraints.items() if data.get('check')
            }
            allowed_check_names = {'catalog_cartitem_quantity_positive'}
            if 'catalog_cartitem_quantity_check' in constraints:
                allowed_check_names.add('catalog_cartitem_quantity_check')
            if set(check_constraints) != allowed_check_names:
                raise RuntimeError('catalog_cartitem has unexpected or missing check constraints.')

            with connection.cursor() as cursor:
                cursor.execute(
                    'SELECT constraint_row.conname, '
                    'pg_get_constraintdef(constraint_row.oid) '
                    'FROM pg_constraint AS constraint_row '
                    'JOIN pg_class AS relation ON relation.oid = constraint_row.conrelid '
                    'JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace '
                    'WHERE namespace.nspname = current_schema() '
                    'AND relation.relname = %s AND constraint_row.contype = %s',
                    [table, 'c'],
                )
                check_definitions = dict(cursor.fetchall())

            def normalized_check(name):
                definition = check_definitions.get(name)
                if definition is None:
                    return None
                normalized = re.sub(r'[\s()"]+', '', definition.lower())
                return normalized.removeprefix('check')

            if normalized_check('catalog_cartitem_quantity_positive') != 'quantity>0':
                raise RuntimeError(
                    'catalog_cartitem_quantity_positive must enforce quantity > 0.'
                )
            if (
                'catalog_cartitem_quantity_check' in allowed_check_names
                and normalized_check('catalog_cartitem_quantity_check') != 'quantity>=0'
            ):
                raise RuntimeError(
                    'catalog_cartitem_quantity_check must enforce quantity >= 0.'
                )
            actual_named_indexes = {
                name: data.get('columns') for name, data in constraints.items()
                if data.get('index') and not data.get('unique') and not data.get('primary_key')
            }
            if actual_named_indexes != expected_indexes:
                raise RuntimeError(
                    'catalog_cartitem foreign-key indexes do not match Cart migration state.'
                )


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ('catalog', '0002_product_productimage_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        AdoptOrCreateCartTables(),
        migrations.RunPython(migrations.RunPython.noop, reject_reverse),
    ]
