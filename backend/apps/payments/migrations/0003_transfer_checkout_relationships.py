import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('checkout', '0001_initial'),
        ('payments', '0002_alter_paymentattempt_options_and_more'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='paymentattempt',
                    name='checkout_intent',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='payment_attempts',
                        to='checkout.checkoutintent',
                    ),
                ),
                migrations.AlterField(
                    model_name='paymentevent',
                    name='checkout_intent',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='payment_events',
                        to='checkout.checkoutintent',
                    ),
                ),
                migrations.AlterField(
                    model_name='razorpaywebhookevent',
                    name='checkout_intent',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='razorpay_webhook_events',
                        to='checkout.checkoutintent',
                    ),
                ),
            ],
        ),
    ]
