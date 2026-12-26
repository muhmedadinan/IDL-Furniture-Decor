import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def reject_reverse(apps, schema_editor):
    raise IrreversibleError(
        'The Wishlist baseline may own existing Wishlist tables and data; '
        'reversing it could delete them.'
    )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('catalog', '0002_product_productimage_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Wishlist',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('customer', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='wishlist', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'catalog_wishlist',
            },
        ),
        migrations.CreateModel(
            name='WishlistItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='wishlist_items', to='catalog.product')),
                ('wishlist', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='wishlist.wishlist')),
            ],
            options={
                'db_table': 'catalog_wishlistitem',
                'constraints': [models.UniqueConstraint(fields=('wishlist', 'product'), name='catalog_wishlistitem_wishlist_product_uniq')],
            },
        ),
        # This must be last: Django reverses operations in reverse order, so
        # this guard runs before either CreateModel could drop an existing table.
        migrations.RunPython(migrations.RunPython.noop, reject_reverse),
    ]
