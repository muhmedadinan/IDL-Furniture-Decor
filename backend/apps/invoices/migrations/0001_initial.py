import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('orders', '0006_transfer_refund_request_state'),
    ]

    operations = [
        migrations.CreateModel(
            name='InvoiceSequence',
            fields=[
                ('id', models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ('next_number', models.PositiveBigIntegerField(default=1)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'invoices_invoicesequence',
                'constraints': [
                    models.CheckConstraint(
                        condition=Q(id=1),
                        name='invoices_sequence_one',
                    ),
                    models.CheckConstraint(
                        condition=Q(next_number__gte=1),
                        name='invoices_sequence_positive',
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name='OrderInvoice',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('invoice_number', models.CharField(editable=False, max_length=64, unique=True)),
                ('sequence_number', models.PositiveBigIntegerField(editable=False, unique=True)),
                ('issued_at', models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ('seller_snapshot', models.JSONField(editable=False)),
                ('customer_snapshot', models.JSONField(editable=False)),
                ('order_snapshot', models.JSONField(editable=False)),
                ('items_snapshot', models.JSONField(editable=False)),
                ('pricing_snapshot', models.JSONField(editable=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='invoice', to='orders.order')),
            ],
            options={
                'db_table': 'invoices_orderinvoice',
                'ordering': ('-issued_at', '-id'),
                'indexes': [
                    models.Index(fields=('issued_at',), name='invoices_ord_inv_issued_idx'),
                ],
                'constraints': [
                    models.CheckConstraint(
                        condition=~Q(invoice_number=''),
                        name='invoices_number_nonempty',
                    ),
                    models.CheckConstraint(
                        condition=Q(sequence_number__gte=1),
                        name='invoices_seq_positive',
                    ),
                ],
            },
        ),
    ]
