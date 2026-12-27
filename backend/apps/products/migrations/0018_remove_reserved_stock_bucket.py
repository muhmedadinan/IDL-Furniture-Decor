from django.db import migrations, models
from django.db.models import F, Q


def require_reserved_bucket_empty(apps, schema_editor):
    Product = apps.get_model('catalog', 'Product')
    alias = schema_editor.connection.alias
    product_ids = list(
        Product.objects.using(alias)
        .filter(reserved_quantity__gt=0)
        .order_by('pk')
        .values_list('pk', flat=True)[:20]
    )
    if product_ids:
        raise RuntimeError(
            'Cannot remove Product.reserved_quantity: legacy reservation release did not '
            f'clear all reserved stock. Sample Product IDs: {product_ids!r}.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0017_transfer_payment_models'),
        ('inventory', '0002_release_legacy_online_reservations'),
    ]

    operations = [
        migrations.RunPython(require_reserved_bucket_empty, reverse_code=migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name='product',
            name='catalog_product_reserved_nonnegative',
        ),
        migrations.RemoveConstraint(
            model_name='product',
            name='catalog_product_inventory_buckets_fit',
        ),
        migrations.RemoveField(
            model_name='product',
            name='reserved_quantity',
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(
                condition=~Q(
                    stock_quantity__lt=(
                        F('quarantined_quantity') + F('non_saleable_quantity')
                    ),
                ),
                name='catalog_product_inventory_buckets_fit',
            ),
        ),
    ]
