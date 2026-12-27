import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('checkout', '0001_initial'),
        ('wallet', '0003_wallet_capture_credit_reasons'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='wallethold',
                    name='checkout_intent',
                    field=models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='wallet_hold',
                        to='checkout.checkoutintent',
                    ),
                ),
            ],
        ),
    ]
