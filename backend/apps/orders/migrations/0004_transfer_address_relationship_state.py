import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('addresses', '0001_initial'),
        ('orders', '0004_checkoutintentitem_offer_discount_inclusive_snapshot_and_more'),
        ('orders', '0003_order_cod_wallet_checkout_idempotency'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='order',
                    name='delivery_address',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='orders',
                        to='addresses.address',
                    ),
                ),
                migrations.AlterField(
                    model_name='checkoutintent',
                    name='delivery_address',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='checkout_intents',
                        to='addresses.address',
                    ),
                ),
            ],
        ),
    ]
