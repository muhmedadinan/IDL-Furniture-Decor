from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('catalog', '0002_product_productimage_and_more'),
        migrations.swappable_dependency('accounts.User'),
    ]

    # Cart tables are owned by apps.cart.0001_initial. Keep this historical graph
    # node because Catalog 0005 and later migrations depend on it.
    operations = []
