from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('addresses', '0002_transfer_address_content_type'),
        ('accounts', '0009_user_google_subject'),
        ('orders', '0004_transfer_address_relationship_state'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name='Address'),
            ],
        ),
    ]
