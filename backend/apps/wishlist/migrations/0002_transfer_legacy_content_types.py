from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def move_wishlist_content_types(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)
    model_names = ('wishlist', 'wishlistitem')

    # Check both names before changing either row. The migration is atomic, and
    # this preflight also avoids partial updates on non-transactional backends.
    for model_name in model_names:
        source_exists = content_types.filter(
            app_label='catalog', model=model_name
        ).exists()
        target_exists = content_types.filter(
            app_label='wishlist', model=model_name
        ).exists()
        if source_exists and target_exists:
            raise RuntimeError(
                f'Both catalog.{model_name} and apps.wishlist.{model_name} content '
                'types exist; reconcile them before migration.'
            )

    for model_name in model_names:
        content_types.filter(
            app_label='catalog', model=model_name
        ).update(app_label='wishlist')


def reject_reverse(apps, schema_editor):
    raise IrreversibleError(
        'Wishlist content-type identities must not be transferred back '
        'independently of the Wishlist table baseline.'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('contenttypes', '0002_remove_content_type_name'),
        ('wishlist', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(move_wishlist_content_types, reject_reverse),
    ]

