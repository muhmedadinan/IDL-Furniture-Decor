from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('wallet', '0002_wallethold'),
    ]

    operations = [
        migrations.AlterField(
            model_name='wallettransaction',
            name='reason',
            field=models.CharField(
                choices=[
                    ('stock_shortage_auto_refund', 'Automatic refund because stock became unavailable'),
                    ('expired_intent_late_capture', 'Automatic Wallet credit for a capture against an explicitly expired checkout intent'),
                    ('additional_capture_auto_refund', 'Automatic Wallet credit for an additional verified capture'),
                    ('pre_shipment_cancellation_auto_refund', 'Automatic eligible pre-shipment cancellation refund'),
                    ('admin_approved_refund', 'Admin-approved cancellation or return refund'),
                    ('checkout_wallet_debit', 'Checkout wallet debit'),
                ],
                max_length=48,
            ),
        ),
        migrations.RemoveConstraint(
            model_name='wallettransaction',
            name='wallet_txn_type_reason_valid',
        ),
        migrations.AddConstraint(
            model_name='wallettransaction',
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(
                        entry_type='credit',
                        reason__in=[
                            'stock_shortage_auto_refund',
                            'expired_intent_late_capture',
                            'additional_capture_auto_refund',
                            'pre_shipment_cancellation_auto_refund',
                            'admin_approved_refund',
                        ],
                    )
                    | models.Q(entry_type='debit', reason='checkout_wallet_debit')
                ),
                name='wallet_txn_type_reason_valid',
            ),
        ),
    ]
