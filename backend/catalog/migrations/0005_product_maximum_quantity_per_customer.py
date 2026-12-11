import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0004_wishlist_wishlistitem'),
    ]

    operations = [
        migrations.AddField(
            model_name='product',
            name='maximum_quantity_per_customer',
            field=models.PositiveSmallIntegerField(
                default=99,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(99),
                ],
            ),
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ('maximum_quantity_per_customer__gte', 1),
                    ('maximum_quantity_per_customer__lte', 99),
                ),
                name='catalog_product_customer_quantity_limit_range',
            ),
        ),
    ]
