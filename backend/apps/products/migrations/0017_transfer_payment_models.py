from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def noop_forward(apps, schema_editor):
    pass


def reject_reverse(apps, schema_editor):
    raise IrreversibleError(
        'Payment models cannot be restored to Catalog independently of their '
        'Payments ownership transfer.'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0016_transfer_inventory_models'),
        ('payments', '0001_initial'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(noop_forward, reject_reverse),
            ],
            state_operations=[
                migrations.DeleteModel(name='PaymentProviderOperation'),
                migrations.DeleteModel(name='RazorpayWebhookEvent'),
                migrations.DeleteModel(name='Refund'),
                migrations.DeleteModel(name='PaymentEvent'),
                migrations.DeleteModel(name='PaymentAttempt'),
            ],
        ),
    ]

