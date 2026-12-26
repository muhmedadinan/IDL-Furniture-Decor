from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import Q


def create_initial_commerce_configuration(apps, schema_editor):
    database = schema_editor.connection.alias
    CommerceConfiguration = apps.get_model('catalog', 'CommerceConfiguration')
    CommerceConfiguration.objects.using(database).get_or_create(
        pk=1,
        defaults={'shipping_amount_inclusive': Decimal('50.00')},
    )


def prevent_commerce_configuration_loss(apps, schema_editor):
    # Reversing 0011 would drop the table and any Admin-configured shipping amount.
    raise IrreversibleError(
        'Migration 0011 cannot be reversed because it would discard the saved shipping configuration.'
    )


class Migration(migrations.Migration):
    dependencies = [
        ('catalog', '0010_payment_lifecycle_foundation'),
    ]

    operations = [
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
        migrations.RunPython(
            create_initial_commerce_configuration,
            reverse_code=prevent_commerce_configuration_loss,
        ),
    ]
