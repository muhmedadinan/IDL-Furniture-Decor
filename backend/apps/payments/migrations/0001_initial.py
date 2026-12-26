from decimal import Decimal
import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import Q


PAYMENT_CONTENT_TYPES = (
    'paymentattempt',
    'paymentevent',
    'refund',
    'razorpaywebhookevent',
    'paymentprovideroperation',
)


def transfer_payment_content_types(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)

    # Preflight all pairs before changing any row. Existing permission records
    # remain attached to their ContentType IDs because rows are relabeled in place.
    for model_name in PAYMENT_CONTENT_TYPES:
        source_exists = content_types.filter(
            app_label='catalog',
            model=model_name,
        ).exists()
        target_exists = content_types.filter(
            app_label='payments',
            model=model_name,
        ).exists()
        if source_exists and target_exists:
            raise RuntimeError(
                f'Both catalog.{model_name} and payments.{model_name} content '
                'types exist; reconcile the conflict before migration.'
            )

    # Missing legacy rows are valid on fresh installations. Existing rows are
    # updated in place, preserving their primary keys and permission references.
    for model_name in PAYMENT_CONTENT_TYPES:
        content_types.filter(
            app_label='catalog',
            model=model_name,
        ).update(app_label='payments')


def reject_reverse_content_type_transfer(apps, schema_editor):
    raise IrreversibleError(
        'Payment ContentType identities must not be transferred back '
        'independently of the Payment model-state transition.'
    )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('catalog', '0016_transfer_inventory_models'),
        ('orders', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('contenttypes', '0002_remove_content_type_name'),
    ]

    operations = [
        migrations.RunPython(
            transfer_payment_content_types,
            reject_reverse_content_type_transfer,
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='PaymentAttempt',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('provider', models.CharField(default='razorpay', max_length=24)),
                        ('attempt_number', models.PositiveSmallIntegerField()),
                        ('provider_order_id', models.CharField(blank=True, max_length=128, null=True)),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('currency', models.CharField(default='INR', max_length=3)),
                        ('status', models.CharField(choices=[('pending', 'Pending'), ('authorized', 'Authorized'), ('failed', 'Failed'), ('captured', 'Captured')], default='pending', max_length=16)),
                        ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_attempts', to='orders.order')),
                    ],
                    options={
                        'db_table': 'catalog_paymentattempt',
                        'ordering': ('order_id', 'attempt_number'),
                        'indexes': [models.Index(fields=['order', 'status'], name='cat_payatt_ord_stat_idx')],
                        'constraints': [
                            models.UniqueConstraint(fields=('order', 'attempt_number'), name='cat_payatt_order_num_uniq'),
                            models.UniqueConstraint(condition=Q(provider_order_id__isnull=False), fields=('provider', 'provider_order_id'), name='cat_payatt_provider_order_uniq'),
                            models.CheckConstraint(condition=Q(provider='razorpay'), name='cat_payatt_provider_valid'),
                            models.CheckConstraint(condition=Q(attempt_number__gt=0), name='cat_payatt_number_positive'),
                            models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_payatt_amount_positive'),
                            models.CheckConstraint(condition=Q(currency='INR'), name='cat_payatt_currency_inr'),
                            models.CheckConstraint(condition=Q(status__in=['pending', 'authorized', 'failed', 'captured']), name='cat_payatt_status_valid'),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='PaymentEvent',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('provider', models.CharField(default='razorpay', max_length=24)),
                        ('provider_event_id', models.CharField(max_length=128)),
                        ('provider_capture_id', models.CharField(max_length=128)),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('currency', models.CharField(default='INR', max_length=3)),
                        ('captured_at', models.DateTimeField()),
                        ('processing_status', models.CharField(choices=[('inventory_committed', 'Inventory committed'), ('refund_pending', 'Refund pending'), ('reconciliation_required', 'Legacy reconciliation required')], max_length=24)),
                        ('reconciliation_note', models.TextField(blank=True)),
                        ('received_at', models.DateTimeField(auto_now_add=True)),
                        ('attempt', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='payment_events', to='payments.paymentattempt')),
                        ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_events', to='orders.order')),
                    ],
                    options={
                        'db_table': 'catalog_paymentevent',
                        'ordering': ('received_at', 'id'),
                        'indexes': [models.Index(fields=['order', 'processing_status'], name='cat_payevt_ord_stat_idx')],
                        'constraints': [
                            models.UniqueConstraint(fields=('provider', 'provider_event_id'), name='cat_payevt_provider_evt_uniq'),
                            models.UniqueConstraint(fields=('provider', 'provider_capture_id'), name='cat_payevt_provider_cap_uniq'),
                            models.CheckConstraint(condition=Q(provider='razorpay'), name='cat_payevt_provider_valid'),
                            models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_payevt_amount_positive'),
                            models.CheckConstraint(condition=Q(currency='INR'), name='cat_payevt_currency_inr'),
                            models.CheckConstraint(condition=Q(processing_status__in=['inventory_committed', 'refund_pending', 'reconciliation_required']), name='cat_payevt_status_valid'),
                            models.CheckConstraint(condition=(~Q(processing_status='reconciliation_required') | ~Q(reconciliation_note='')), name='cat_payevt_recon_note'),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='Refund',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('provider', models.CharField(default='razorpay', max_length=24)),
                        ('provider_refund_id', models.CharField(blank=True, max_length=128, null=True)),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('currency', models.CharField(default='INR', max_length=3)),
                        ('status', models.CharField(choices=[('requested', 'Requested'), ('processing', 'Processing'), ('succeeded', 'Succeeded'), ('failed', 'Failed')], default='requested', max_length=16)),
                        ('reason_code', models.CharField(choices=[('late_capture', 'Capture after expiry or cancellation'), ('additional_capture', 'Additional capture'), ('order_cancelled', 'Online order cancelled')], max_length=24)),
                        ('reason', models.TextField(blank=True)),
                        ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('completed_at', models.DateTimeField(blank=True, null=True)),
                        ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='refunds', to='orders.order')),
                        ('payment_event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='refunds', to='payments.paymentevent')),
                        ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='requested_order_refunds', to=settings.AUTH_USER_MODEL)),
                    ],
                    options={
                        'db_table': 'catalog_refund',
                        'ordering': ('created_at', 'id'),
                        'indexes': [models.Index(fields=['order', 'status'], name='cat_refund_ord_stat_idx')],
                        'constraints': [
                            models.UniqueConstraint(condition=Q(provider_refund_id__isnull=False), fields=('provider', 'provider_refund_id'), name='cat_refund_provider_id_uniq'),
                            models.CheckConstraint(condition=Q(provider='razorpay'), name='cat_refund_provider_valid'),
                            models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_refund_amount_positive'),
                            models.CheckConstraint(condition=Q(currency='INR'), name='cat_refund_currency_inr'),
                            models.CheckConstraint(condition=Q(status__in=['requested', 'processing', 'succeeded', 'failed']), name='cat_refund_status_valid'),
                            models.CheckConstraint(condition=Q(reason_code__in=['late_capture', 'additional_capture', 'order_cancelled']), name='cat_refund_reason_valid'),
                            models.CheckConstraint(condition=((Q(status='succeeded', completed_at__isnull=False, provider_refund_id__isnull=False) & ~Q(provider_refund_id='')) | (~Q(status='succeeded') & Q(completed_at__isnull=True))), name='cat_refund_completion_valid'),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='RazorpayWebhookEvent',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('provider_event_id', models.CharField(max_length=128, unique=True)),
                        ('event_type', models.CharField(max_length=64)),
                        ('provider_payment_id', models.CharField(blank=True, max_length=128)),
                        ('provider_order_id', models.CharField(blank=True, max_length=128)),
                        ('provider_refund_id', models.CharField(blank=True, max_length=128)),
                        ('provider_receipt', models.CharField(blank=True, max_length=128)),
                        ('amount_paise', models.PositiveBigIntegerField(blank=True, null=True)),
                        ('currency', models.CharField(blank=True, max_length=3)),
                        ('occurred_at', models.DateTimeField(blank=True, null=True)),
                        ('payload_fingerprint', models.CharField(max_length=64)),
                        ('status', models.CharField(choices=[('received', 'Received'), ('processed', 'Processed'), ('ignored', 'Ignored'), ('failed', 'Failed'), ('reconciliation_required', 'Reconciliation required')], default='received', max_length=32)),
                        ('processing_attempt_count', models.PositiveSmallIntegerField(default=0)),
                        ('safe_error_code', models.CharField(blank=True, max_length=64)),
                        ('received_at', models.DateTimeField(auto_now_add=True)),
                        ('processed_at', models.DateTimeField(blank=True, null=True)),
                        ('attempt', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='payments.paymentattempt')),
                        ('order', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='orders.order')),
                        ('payment_event', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='payments.paymentevent')),
                        ('refund', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='payments.refund')),
                    ],
                    options={
                        'db_table': 'catalog_razorpaywebhookevent',
                        'ordering': ('received_at', 'id'),
                        'indexes': [
                            models.Index(fields=['status', 'received_at'], name='cat_rzw_evt_status_time_idx'),
                            models.Index(fields=['provider_payment_id'], name='cat_rzw_evt_payment_idx'),
                        ],
                        'constraints': [
                            models.CheckConstraint(condition=~Q(provider_event_id=''), name='cat_rzw_evt_event_id_nonempty'),
                            models.CheckConstraint(condition=~Q(event_type=''), name='cat_rzw_evt_type_nonempty'),
                            models.CheckConstraint(condition=Q(status__in=['received', 'processed', 'ignored', 'failed', 'reconciliation_required']), name='cat_rzw_evt_status_valid'),
                            models.CheckConstraint(condition=(Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=False)) | (~Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=True)), name='cat_rzw_evt_proc_time_valid'),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='PaymentProviderOperation',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('operation_type', models.CharField(choices=[('create_order', 'Create provider order'), ('create_refund', 'Create provider refund')], max_length=24)),
                        ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('request_fingerprint', models.CharField(max_length=64)),
                        ('status', models.CharField(choices=[('pending', 'Pending'), ('submitting', 'Submitting'), ('succeeded', 'Succeeded'), ('unknown', 'Unknown outcome'), ('failed', 'Failed'), ('reconciliation_required', 'Reconciliation required')], default='pending', max_length=32)),
                        ('provider_reference_id', models.CharField(blank=True, max_length=128)),
                        ('attempt_count', models.PositiveSmallIntegerField(default=0)),
                        ('safe_error_code', models.CharField(blank=True, max_length=64)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('payment_attempt', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='provider_operations', to='payments.paymentattempt')),
                        ('refund', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='provider_operations', to='payments.refund')),
                    ],
                    options={
                        'db_table': 'catalog_paymentprovideroperation',
                        'ordering': ('created_at', 'id'),
                        'indexes': [models.Index(fields=['status', 'updated_at'], name='cat_payop_status_time_idx')],
                        'constraints': [
                            models.UniqueConstraint(condition=Q(operation_type='create_order'), fields=('payment_attempt',), name='cat_payop_attempt_order_uniq'),
                            models.UniqueConstraint(condition=Q(operation_type='create_refund'), fields=('refund',), name='cat_payop_refund_uniq'),
                            models.UniqueConstraint(condition=~Q(provider_reference_id=''), fields=('operation_type', 'provider_reference_id'), name='cat_payop_provider_ref_uniq'),
                            models.CheckConstraint(condition=(Q(operation_type='create_order', payment_attempt__isnull=False, refund__isnull=True) | Q(operation_type='create_refund', payment_attempt__isnull=True, refund__isnull=False)), name='cat_payop_link_shape_valid'),
                            models.CheckConstraint(condition=Q(operation_type__in=['create_order', 'create_refund']), name='cat_payop_type_valid'),
                            models.CheckConstraint(condition=Q(status__in=['pending', 'submitting', 'succeeded', 'unknown', 'failed', 'reconciliation_required']), name='cat_payop_status_valid'),
                            models.CheckConstraint(condition=Q(request_fingerprint__regex=r'^[0-9a-f]{64}$'), name='cat_payop_fingerprint_valid'),
                            models.CheckConstraint(condition=(~Q(status='succeeded') | ~Q(provider_reference_id='')), name='cat_payop_success_ref_valid'),
                        ],
                    },
                ),
            ],
        ),
    ]

