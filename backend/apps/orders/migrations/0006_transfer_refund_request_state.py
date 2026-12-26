from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('orders', '0005_transfer_checkout_state'),
        ('returns_refunds', '0001_initial'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name='CustomerRefundRequest'),
            ],
        ),
    ]
