from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0006_transfer_refund_request_state'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='order',
            name='catalog_order_payment_verification_consistent',
        ),
        migrations.AddConstraint(
            model_name='order',
            constraint=models.CheckConstraint(
                condition=(
                    Q(
                        payment_method='razorpay',
                        payment_status__in=[
                            'paid', 'refund_pending', 'partially_refunded', 'refunded',
                        ],
                        payment_verification_reference__isnull=False,
                        payment_verified_at__isnull=False,
                    )
                    | Q(
                        payment_method='razorpay',
                        payment_status__in=['pending', 'authorized', 'failed'],
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                    | Q(
                        payment_method='cod',
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                    | Q(
                        payment_method='wallet',
                        payment_status__in=[
                            'paid', 'partially_refunded', 'refunded',
                        ],
                        payment_verification_reference__isnull=True,
                        payment_verified_at__isnull=True,
                    )
                ),
                name='catalog_order_payment_verification_consistent',
            ),
        ),
    ]
