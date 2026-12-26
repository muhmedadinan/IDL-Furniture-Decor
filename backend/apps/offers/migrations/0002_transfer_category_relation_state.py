from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('offers', '0001_initial'),
        ('category', '0001_initial'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.AlterField(
                    model_name='offer',
                    name='eligible_categories',
                    field=models.ManyToManyField(
                        blank=True,
                        related_name='eligible_offers',
                        to='category.category',
                    ),
                ),
            ],
        ),
    ]
