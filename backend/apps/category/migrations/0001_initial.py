import django.db.models.functions.text
from django.db import migrations, models
from django.db.models import Q


def _transfer_content_type(apps, schema_editor, source_label, target_label):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)
    source = content_types.filter(app_label=source_label, model='category')
    target = content_types.filter(app_label=target_label, model='category')

    if source.exists() and target.exists():
        raise RuntimeError(
            f'Both {source_label}.category and {target_label}.category content '
            'types exist; reconcile them before transferring identity.'
        )

    if source.exists():
        source.update(app_label=target_label)


def transfer_category_content_type(apps, schema_editor):
    _transfer_content_type(apps, schema_editor, 'catalog', 'category')


def restore_catalog_category_content_type(apps, schema_editor):
    _transfer_content_type(apps, schema_editor, 'category', 'catalog')


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ('catalog', '0018_remove_reserved_stock_bucket'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='Category',
                    fields=[
                        ('id', models.BigAutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name='ID',
                        )),
                        ('name', models.CharField(max_length=120)),
                        ('slug', models.SlugField(
                            blank=True,
                            max_length=140,
                            unique=True,
                        )),
                        ('description', models.TextField(blank=True)),
                        ('is_active', models.BooleanField(default=True)),
                        ('is_deleted', models.BooleanField(default=False)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                    ],
                    options={
                        'db_table': 'catalog_category',
                        'ordering': ('-created_at', '-id'),
                        'verbose_name_plural': 'categories',
                        'constraints': [
                            models.UniqueConstraint(
                                django.db.models.functions.text.Lower('name'),
                                condition=Q(is_deleted=False),
                                name='catalog_category_live_name_ci_uniq',
                            ),
                        ],
                    },
                ),
            ],
        ),
        migrations.RunPython(
            transfer_category_content_type,
            restore_catalog_category_content_type,
        ),
    ]
