from django.db import migrations, models
from django.db.models import Q
from django.db.migrations.exceptions import IrreversibleError


def refuse_to_remove_used_checkout_keys(apps, schema_editor):
    Order = apps.get_model('orders', 'Order')
    using = schema_editor.connection.alias
    if Order.objects.using(using).filter(checkout_idempotency_key__isnull=False).exists():
        raise IrreversibleError(
            'COD Wallet checkout idempotency keys are in use and cannot be removed safely.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0002_checkoutintent_checkoutintentitem_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='order',
            name='checkout_idempotency_key',
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='order',
            name='checkout_request_fingerprint',
            field=models.CharField(blank=True, editable=False, max_length=64, null=True),
        ),
        migrations.AddConstraint(
            model_name='order',
            constraint=models.UniqueConstraint(
                fields=('customer', 'checkout_idempotency_key'),
                name='orders_customer_checkout_key_uniq',
            ),
        ),
        migrations.AddConstraint(
            model_name='order',
            constraint=models.CheckConstraint(
                condition=(
                    Q(checkout_idempotency_key__isnull=True, checkout_request_fingerprint__isnull=True)
                    | Q(checkout_idempotency_key__isnull=False, checkout_request_fingerprint__isnull=False)
                ),
                name='orders_checkout_key_fingerprint_pair',
            ),
        ),
        # This reverse check runs before reverse schema operations and prevents
        # dropping durable replay identity after any COD + Wallet Order exists.
        migrations.RunPython(migrations.RunPython.noop, refuse_to_remove_used_checkout_keys),
    ]
