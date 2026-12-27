from decimal import Decimal

from django.db import migrations, models
from django.db.models import F, Q
from django.core.validators import MaxValueValidator, MinValueValidator


def backfill_order_item_price_snapshots(apps, schema_editor):
    database = schema_editor.connection.alias
    OrderItem = apps.get_model('catalog', 'OrderItem')
    OrderItem.objects.using(database).update(
        original_unit_price_inclusive=F('unit_price_inclusive'),
        discount_percentage_snapshot=Decimal('0.00'),
    )


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0013_customer_refund_request'),
    ]

    operations = [
        migrations.AddField(
            model_name='product',
            name='discount_percentage',
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal('0.00'),
                max_digits=5,
                validators=[
                    MinValueValidator(Decimal('0.00')),
                    MaxValueValidator(Decimal('99.00')),
                ],
            ),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='original_unit_price_inclusive',
            field=models.DecimalField(
                decimal_places=2,
                max_digits=12,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='discount_percentage_snapshot',
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal('0.00'),
                max_digits=5,
            ),
            preserve_default=False,
        ),
        migrations.RunPython(
            backfill_order_item_price_snapshots,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name='orderitem',
            name='original_unit_price_inclusive',
            field=models.DecimalField(decimal_places=2, max_digits=12),
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(
                condition=(
                    Q(discount_percentage__gte=Decimal('0.00'))
                    & Q(discount_percentage__lte=Decimal('99.00'))
                ),
                name='cat_prod_discount_range',
            ),
        ),
        migrations.AddConstraint(
            model_name='orderitem',
            constraint=models.CheckConstraint(
                condition=Q(original_unit_price_inclusive__gt=Decimal('0.00')),
                name='cat_oi_orig_price_pos',
            ),
        ),
        migrations.AddConstraint(
            model_name='orderitem',
            constraint=models.CheckConstraint(
                condition=(
                    Q(discount_percentage_snapshot__gte=Decimal('0.00'))
                    & Q(discount_percentage_snapshot__lte=Decimal('99.00'))
                ),
                name='cat_oi_discount_range',
            ),
        ),
    ]
