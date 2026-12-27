from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def transfer_commerce_configuration_content_type(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)

    source_exists = content_types.filter(
        app_label='catalog',
        model='commerceconfiguration',
    ).exists()
    target_exists = content_types.filter(
        app_label='orders',
        model='commerceconfiguration',
    ).exists()
    if source_exists and target_exists:
        raise RuntimeError(
            'Both catalog.commerceconfiguration and orders.commerceconfiguration '
            'content types exist; reconcile the conflict before migration.'
        )

    # A missing legacy row is expected on fresh installs. Updating the existing
    # row in place preserves its primary key and all permission references.
    if source_exists:
        content_types.filter(
            app_label='catalog',
            model='commerceconfiguration',
        ).update(app_label='orders')


def reject_reverse_content_type_transfer(apps, schema_editor):
    raise IrreversibleError(
        'CommerceConfiguration ContentType identity must not be transferred back '
        'independently of the model-state transition.'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0019_transfer_category_state'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('orders', '0008_commerceconfiguration'),
    ]

    operations = [
        migrations.RunPython(
            transfer_commerce_configuration_content_type,
            reject_reverse_content_type_transfer,
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name='CommerceConfiguration'),
            ],
        ),
    ]
