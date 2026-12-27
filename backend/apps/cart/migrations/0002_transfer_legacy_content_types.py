from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def transfer_content_types(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    manager = ContentType.objects.using(schema_editor.connection.alias)
    names = ('cart', 'cartitem')
    for name in names:
        if (
            manager.filter(app_label='catalog', model=name).exists()
            and manager.filter(app_label='cart', model=name).exists()
        ):
            raise RuntimeError(
                f'Both catalog.{name} and apps.cart.{name} content types exist; '
                'reconcile before migration.'
            )
    for name in names:
        manager.filter(app_label='catalog', model=name).update(app_label='cart')


def irreversible(apps, schema_editor):
    raise IrreversibleError('Cart ContentType identity transfer is irreversible.')


class Migration(migrations.Migration):
    dependencies = [
        ('contenttypes', '0002_remove_content_type_name'),
        ('cart', '0001_initial'),
    ]
    operations = [migrations.RunPython(transfer_content_types, irreversible)]
