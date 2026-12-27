from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0007_allow_wallet_order_refund_statuses'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='CommerceConfiguration',
                    fields=[
                        (
                            'id',
                            models.PositiveSmallIntegerField(
                                default=1,
                                editable=False,
                                primary_key=True,
                                serialize=False,
                            ),
                        ),
                        (
                            'shipping_amount_inclusive',
                            models.DecimalField(
                                decimal_places=2,
                                default=Decimal('50.00'),
                                max_digits=10,
                                validators=[MinValueValidator(Decimal('0.00'))],
                            ),
                        ),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                    ],
                    options={
                        'db_table': 'catalog_commerceconfiguration',
                        'constraints': [
                            models.CheckConstraint(
                                condition=Q(id=1),
                                name='catalog_commerce_config_one',
                            ),
                            models.CheckConstraint(
                                condition=Q(shipping_amount_inclusive__gte=Decimal('0.00')),
                                name='catalog_commerce_ship_nonneg',
                            ),
                        ],
                    },
                ),
            ],
        ),
    ]
