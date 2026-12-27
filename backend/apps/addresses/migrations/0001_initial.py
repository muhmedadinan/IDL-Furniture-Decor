import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ('accounts', '0009_user_google_subject'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='Address',
                    fields=[
                        ('id', models.BigAutoField(
                            auto_created=True,
                            primary_key=True,
                            serialize=False,
                            verbose_name='ID',
                        )),
                        ('full_name', models.CharField(max_length=150)),
                        ('phone_number', models.CharField(max_length=20)),
                        ('address_type', models.CharField(
                            choices=[
                                ('home', 'Home'),
                                ('work', 'Work'),
                                ('other', 'Other'),
                            ],
                            default='home',
                            max_length=10,
                        )),
                        ('address_line_1', models.CharField(max_length=255)),
                        ('address_line_2', models.CharField(
                            blank=True,
                            max_length=255,
                        )),
                        ('city', models.CharField(max_length=100)),
                        ('state', models.CharField(max_length=100)),
                        ('postal_code', models.CharField(max_length=20)),
                        ('country', models.CharField(
                            default='India',
                            max_length=100,
                        )),
                        ('is_default', models.BooleanField(default=False)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('user', models.ForeignKey(
                            on_delete=django.db.models.deletion.CASCADE,
                            related_name='addresses',
                            to=settings.AUTH_USER_MODEL,
                        )),
                    ],
                    options={
                        'db_table': 'accounts_address',
                    },
                ),
            ],
        ),
    ]
