import uuid
from decimal import Decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import Q


def _transfer_content_type(apps, schema_editor, source_label, target_label):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)
    source = content_types.filter(app_label=source_label, model='customerrefundrequest')
    target = content_types.filter(app_label=target_label, model='customerrefundrequest')

    if source.exists() and target.exists():
        raise RuntimeError(
            f'Both {source_label}.customerrefundrequest and '
            f'{target_label}.customerrefundrequest content types exist; '
            'reconcile them before transferring identity.'
        )

    if source.exists():
        source.update(app_label=target_label)


def transfer_refund_request_content_type(apps, schema_editor):
    _transfer_content_type(apps, schema_editor, 'orders', 'returns_refunds')


def restore_refund_request_content_type(apps, schema_editor):
    _transfer_content_type(apps, schema_editor, 'returns_refunds', 'orders')


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ('contenttypes', '0002_remove_content_type_name'),
        ('orders', '0005_transfer_checkout_state'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='CustomerRefundRequest',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('currency', models.CharField(default='INR', max_length=3)),
                        ('status', models.CharField(choices=[('pending_review', 'Pending Admin review'), ('approved', 'Approved'), ('rejected', 'Rejected')], default='pending_review', max_length=24)),
                        ('source', models.CharField(choices=[('customer', 'Customer cancellation'), ('admin', 'Admin cancellation')], max_length=12)),
                        ('reason', models.TextField()),
                        ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('requested_at', models.DateTimeField(auto_now_add=True)),
                        ('decided_at', models.DateTimeField(blank=True, null=True)),
                        ('rejection_reason', models.TextField(blank=True)),
                        ('customer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='customer_refund_requests', to=settings.AUTH_USER_MODEL)),
                        ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decided_customer_refund_requests', to=settings.AUTH_USER_MODEL)),
                        ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='customer_refund_request', to='orders.order')),
                    ],
                    options={
                        'db_table': 'catalog_customerrefundrequest',
                        'ordering': ('-requested_at', '-id'),
                        'indexes': [models.Index(fields=['status', 'requested_at'], name='cat_creq_status_time_idx')],
                        'constraints': [
                            models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_creq_amount_positive'),
                            models.CheckConstraint(condition=Q(currency='INR'), name='cat_creq_currency_inr'),
                            models.CheckConstraint(condition=Q(status__in=['pending_review', 'approved', 'rejected']), name='cat_creq_status_valid'),
                            models.CheckConstraint(condition=Q(source__in=['customer', 'admin']), name='cat_creq_source_valid'),
                            models.CheckConstraint(condition=Q(reason__regex=r'\S'), name='cat_creq_reason_required'),
                            models.CheckConstraint(condition=(Q(status='pending_review', decided_at__isnull=True, decided_by__isnull=True, rejection_reason='') | Q(status='approved', decided_at__isnull=False, decided_by__isnull=False, rejection_reason='') | (Q(status='rejected', decided_at__isnull=False, decided_by__isnull=False) & Q(rejection_reason__regex=r'\S'))), name='cat_creq_decision_valid'),
                        ],
                    },
                ),
            ],
        ),
        migrations.RunPython(
            transfer_refund_request_content_type,
            restore_refund_request_content_type,
        ),
    ]
