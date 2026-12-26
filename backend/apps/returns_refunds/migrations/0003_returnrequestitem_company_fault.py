from decimal import Decimal

from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('returns_refunds', '0002_returnrequest_returnrequestitem'),
    ]

    operations = [
        migrations.AddField(
            model_name='returnrequestitem',
            name='company_fault',
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name='returnrequest',
            constraint=models.CheckConstraint(
                condition=(
                    Q(
                        wallet_credited=True,
                        wallet_transaction_id__isnull=False,
                        refund_amount__gt=Decimal('0.00'),
                    )
                    | Q(
                        wallet_credited=False,
                        wallet_transaction_id__isnull=True,
                    )
                ),
                name='retreq_wallet_credit_consistent',
            ),
        ),
    ]
