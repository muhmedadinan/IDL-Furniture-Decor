from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


INVENTORY_CONTENT_TYPES = (
    'inventoryreservation',
    'inventorymovement',
)


def transfer_inventory_content_types(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)

    # Check every source/destination pair before updating any row. Never merge
    # permissions when both app labels already have a ContentType.
    for model_name in INVENTORY_CONTENT_TYPES:
        source_exists = content_types.filter(
            app_label='catalog',
            model=model_name,
        ).exists()
        target_exists = content_types.filter(
            app_label='inventory',
            model=model_name,
        ).exists()
        if source_exists and target_exists:
            raise RuntimeError(
                f'Both catalog.{model_name} and inventory.{model_name} content '
                'types exist; reconcile the conflict before migration.'
            )

    # A source row may be absent on a fresh installation. Existing rows are
    # relabeled in place so their IDs and permission references are preserved.
    for model_name in INVENTORY_CONTENT_TYPES:
        content_types.filter(
            app_label='catalog',
            model=model_name,
        ).update(app_label='inventory')


def reject_reverse_inventory_content_type_transfer(apps, schema_editor):
    raise IrreversibleError(
        'Inventory ContentType identities must not be transferred back '
        'independently of the Inventory model-state transition.'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0015_transfer_order_models'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('inventory', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(
            transfer_inventory_content_types,
            reject_reverse_inventory_content_type_transfer,
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name='InventoryMovement'),
                migrations.DeleteModel(name='InventoryReservation'),
            ],
        ),
    ]
