import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('catalog', '0018_remove_reserved_stock_bucket'),
        ('category', '0001_initial'),
        ('offers', '0002_transfer_category_relation_state'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='product',
                    name='category',
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='products',
                        to='category.category',
                    ),
                ),
                migrations.DeleteModel(
                    name='Category',
                ),
            ],
        ),
    ]
