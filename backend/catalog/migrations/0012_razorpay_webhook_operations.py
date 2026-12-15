import uuid

from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0011_commerceconfiguration'),
    ]

    operations = [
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
                ('attempt', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='catalog.paymentattempt')),
                ('order', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='catalog.order')),
                ('payment_event', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='catalog.paymentevent')),
                ('refund', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='razorpay_webhook_events', to='catalog.refund')),
            ],
            options={'ordering': ('received_at', 'id')},
        ),
        migrations.AddIndex(
            model_name='razorpaywebhookevent',
            index=models.Index(fields=['status', 'received_at'], name='cat_rzw_evt_status_time_idx'),
        ),
        migrations.AddIndex(
            model_name='razorpaywebhookevent',
            index=models.Index(fields=['provider_payment_id'], name='cat_rzw_evt_payment_idx'),
        ),
        migrations.AddConstraint(
            model_name='razorpaywebhookevent',
            constraint=models.CheckConstraint(condition=~Q(provider_event_id=''), name='cat_rzw_evt_event_id_nonempty'),
        ),
        migrations.AddConstraint(
            model_name='razorpaywebhookevent',
            constraint=models.CheckConstraint(condition=~Q(event_type=''), name='cat_rzw_evt_type_nonempty'),
        ),
        migrations.AddConstraint(
            model_name='razorpaywebhookevent',
            constraint=models.CheckConstraint(condition=Q(status__in=['received', 'processed', 'ignored', 'failed', 'reconciliation_required']), name='cat_rzw_evt_status_valid'),
        ),
        migrations.AddConstraint(
            model_name='razorpaywebhookevent',
            constraint=models.CheckConstraint(
                condition=(Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=False))
                | (~Q(status__in=['processed', 'ignored']) & Q(processed_at__isnull=True)),
                name='cat_rzw_evt_proc_time_valid',
            ),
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
                ('payment_attempt', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='provider_operations', to='catalog.paymentattempt')),
                ('refund', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='provider_operations', to='catalog.refund')),
            ],
            options={'ordering': ('created_at', 'id')},
        ),
        migrations.AddIndex(
            model_name='paymentprovideroperation',
            index=models.Index(fields=['status', 'updated_at'], name='cat_payop_status_time_idx'),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.UniqueConstraint(condition=Q(operation_type='create_order'), fields=('payment_attempt',), name='cat_payop_attempt_order_uniq'),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.UniqueConstraint(condition=Q(operation_type='create_refund'), fields=('refund',), name='cat_payop_refund_uniq'),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.UniqueConstraint(condition=~Q(provider_reference_id=''), fields=('operation_type', 'provider_reference_id'), name='cat_payop_provider_ref_uniq'),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.CheckConstraint(
                condition=(Q(operation_type='create_order', payment_attempt__isnull=False, refund__isnull=True)
                           | Q(operation_type='create_refund', payment_attempt__isnull=True, refund__isnull=False)),
                name='cat_payop_link_shape_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.CheckConstraint(condition=Q(operation_type__in=['create_order', 'create_refund']), name='cat_payop_type_valid'),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.CheckConstraint(condition=Q(status__in=['pending', 'submitting', 'succeeded', 'unknown', 'failed', 'reconciliation_required']), name='cat_payop_status_valid'),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.CheckConstraint(condition=Q(request_fingerprint__regex=r'^[0-9a-f]{64}$'), name='cat_payop_fingerprint_valid'),
        ),
        migrations.AddConstraint(
            model_name='paymentprovideroperation',
            constraint=models.CheckConstraint(
                condition=(~Q(status='succeeded') | ~Q(provider_reference_id='')),
                name='cat_payop_success_ref_valid',
            ),
        ),
    ]
