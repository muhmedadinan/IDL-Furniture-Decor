from django.db import migrations


def _transfer_content_type(apps, schema_editor, source_label, target_label):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)
    source = content_types.filter(app_label=source_label, model='address')
    target = content_types.filter(app_label=target_label, model='address')

    if source.exists() and target.exists():
        raise RuntimeError(
            f'Both {source_label}.address and {target_label}.address content '
            'types exist; reconcile them before transferring identity.'
        )

    if source.exists():
        source.update(app_label=target_label)


def transfer_address_content_type(apps, schema_editor):
    _transfer_content_type(apps, schema_editor, 'accounts', 'addresses')


def restore_address_content_type(apps, schema_editor):
    _transfer_content_type(apps, schema_editor, 'addresses', 'accounts')


class Migration(migrations.Migration):
    dependencies = [
        ('addresses', '0001_initial'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]

    operations = [
        migrations.RunPython(
            transfer_address_content_type,
            restore_address_content_type,
        ),
    ]
