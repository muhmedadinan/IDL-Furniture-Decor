from django.db import migrations, models
import django.db.models.deletion
from django.db.migrations.exceptions import IrreversibleError


ORDER_CONTENT_TYPES = (
    'order',
    'orderitem',
    'orderstatushistory',
    'customerrefundrequest',
)


def transfer_order_content_types(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)

    # Preflight every pair before changing any row. Never merge permissions or
    # discard a destination ContentType if both identities already exist.
    for model_name in ORDER_CONTENT_TYPES:
        source_exists = content_types.filter(
            app_label='catalog',
            model=model_name,
        ).exists()
        target_exists = content_types.filter(
            app_label='orders',
            model=model_name,
        ).exists()
        if source_exists and target_exists:
            raise RuntimeError(
                f'Both catalog.{model_name} and orders.{model_name} content '
                'types exist; reconcile the conflict before migration.'
            )

    # A missing legacy row is expected on fresh installs. Updating the existing
    # row in place preserves its primary key and all permission references.
    for model_name in ORDER_CONTENT_TYPES:
        content_types.filter(
            app_label='catalog',
            model=model_name,
        ).update(app_label='orders')


def reject_reverse_content_type_transfer(apps, schema_editor):
    raise IrreversibleError(
        'Order ContentType identities must not be transferred back independently '
        'of the Order model-state transition.'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0014_product_discounts_order_price_snapshots'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('orders', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(
            transfer_order_content_types,
            reject_reverse_content_type_transfer,
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='inventoryreservation',
                    name='order_item',
                    field=models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='inventory_reservation',
                        to='orders.orderitem',
                    ),
                ),
                migrations.AlterField(
                    model_name='inventorymovement',
                    name='order_item',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='inventory_movements',
                        to='orders.orderitem',
                    ),
                ),
                migrations.AlterField(
                    model_name='paymentattempt',
                    name='order',
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='payment_attempts',
                        to='orders.order',
                    ),
                ),
                migrations.AlterField(
                    model_name='paymentevent',
                    name='order',
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='payment_events',
                        to='orders.order',
                    ),
                ),
                migrations.AlterField(
                    model_name='refund',
                    name='order',
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='refunds',
                        to='orders.order',
                    ),
                ),
                migrations.AlterField(
                    model_name='razorpaywebhookevent',
                    name='order',
                    field=models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='razorpay_webhook_events',
                        to='orders.order',
                    ),
                ),
                migrations.DeleteModel(name='CustomerRefundRequest'),
                migrations.DeleteModel(name='OrderStatusHistory'),
                migrations.DeleteModel(name='OrderItem'),
                migrations.DeleteModel(name='Order'),
            ],
        ),
    ]
