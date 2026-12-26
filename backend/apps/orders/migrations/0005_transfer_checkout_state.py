import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('checkout', '0001_initial'),
        ('orders', '0004_transfer_address_relationship_state'),
        ('payments', '0003_transfer_checkout_relationships'),
        ('wallet', '0004_transfer_checkout_relationship'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='order',
                    name='checkout_intent',
                    field=models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='order',
                        to='checkout.checkoutintent',
                    ),
                ),
                migrations.DeleteModel(name='CheckoutIntentItem'),
                migrations.DeleteModel(name='CheckoutIntent'),
            ],
        ),
    ]
