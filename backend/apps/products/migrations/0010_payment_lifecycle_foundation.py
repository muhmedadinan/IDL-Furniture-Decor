from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q
from django.db.migrations.exceptions import IrreversibleError
import uuid


def validate_legacy_payment_data(apps, schema_editor):
    """Reject malformed legacy payment metadata before creating the ledger."""
    database = schema_editor.connection.alias
    Order = apps.get_model('catalog', 'Order')
    verified_statuses = {'paid', 'refund_pending', 'partially_refunded', 'refunded'}
    unverified_statuses = {'pending', 'authorized', 'failed'}
    issues = []
    issue_count = 0

    for order in Order.objects.using(database).order_by('pk').iterator(chunk_size=500):
        reference = order.payment_verification_reference
        verified_at = order.payment_verified_at
        reasons = []

        if reference is not None and not reference.strip():
            reasons.append('payment reference is empty or whitespace-only')

        if order.payment_method == 'razorpay':
            if order.payment_status in verified_statuses:
                if reference is None or not reference.strip():
                    reasons.append('verified payment status requires a non-empty payment reference')
                if verified_at is None:
                    reasons.append('verified payment status requires a verification timestamp')
            elif order.payment_status in unverified_statuses:
                if reference is not None:
                    reasons.append('unverified payment status must not have a payment reference')
                if verified_at is not None:
                    reasons.append('unverified payment status must not have a verification timestamp')
            else:
                reasons.append('payment status is unsupported for Razorpay')
        elif order.payment_method == 'cod':
            if reference is not None:
                reasons.append('COD order must not have a Razorpay payment reference')
            if verified_at is not None:
                reasons.append('COD order must not have a Razorpay verification timestamp')
        else:
            reasons.append('payment method is unsupported')

        if reasons:
            issue_count += 1
            if len(issues) < 50:
                issues.append(
                    f'Order {order.pk} (method={order.payment_method}, '
                    f'status={order.payment_status}): {"; ".join(reasons)}'
                )

    if issue_count:
        details = '\n'.join(issues)
        remaining = issue_count - len(issues)
        suffix = f'\n... and {remaining} more affected order(s).' if remaining else ''
        raise RuntimeError(
            'Payment lifecycle migration stopped before creating payment tables or '
            f'backfilling records: {issue_count} inconsistent legacy order(s).\n'
            f'{details}{suffix}'
        )


def backfill_existing_payment_records(apps, schema_editor):
    """Preserve existing online attempts and verified captures in the new ledger."""
    database = schema_editor.connection.alias
    Order = apps.get_model('catalog', 'Order')
    PaymentAttempt = apps.get_model('catalog', 'PaymentAttempt')
    PaymentEvent = apps.get_model('catalog', 'PaymentEvent')
    attempt_status_by_payment_status = {
        'pending': 'pending',
        'authorized': 'authorized',
        'failed': 'failed',
        'paid': 'captured',
        'refund_pending': 'captured',
        'partially_refunded': 'captured',
        'refunded': 'captured',
    }

    for order in Order.objects.using(database).filter(payment_method='razorpay').iterator(chunk_size=500):
        attempt, _ = PaymentAttempt.objects.using(database).get_or_create(
            order_id=order.pk,
            attempt_number=1,
            defaults={
                'provider': 'razorpay',
                'amount': order.payable_total_inclusive,
                'currency': order.currency,
                'status': attempt_status_by_payment_status[order.payment_status],
            },
        )
        if not order.payment_verification_reference:
            continue

        ambiguous_refund_state = (
            order.payment_status in {'refund_pending', 'partially_refunded', 'refunded'}
            or order.status in {'cancelled', 'expired'}
        )
        processing_status = (
            'reconciliation_required'
            if ambiguous_refund_state
            else 'inventory_committed'
        )
        reconciliation_note = ''
        if ambiguous_refund_state:
            reconciliation_note = (
                'Legacy order requires manual payment/refund reconciliation. '
                f'Historical order status={order.status}; payment status={order.payment_status}. '
                'No actionable refund request was created.'
            )
        PaymentEvent.objects.using(database).get_or_create(
            provider='razorpay',
            provider_capture_id=order.payment_verification_reference,
            defaults={
                'order_id': order.pk,
                'attempt_id': attempt.pk,
                'provider_event_id': f'legacy-order-{order.pk}',
                'amount': order.payable_total_inclusive,
                'currency': order.currency,
                'captured_at': order.payment_verified_at,
                'processing_status': processing_status,
                'reconciliation_note': reconciliation_note,
            },
        )


def prevent_reverse_payment_ledger(apps, schema_editor):
    raise IrreversibleError(
        'Payment attempt, capture, and refund history cannot be safely reconstructed after rollback.'
    )


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0009_finalize_inventory_movement_constraints'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(validate_legacy_payment_data, migrations.RunPython.noop),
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
                ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_attempts', to='catalog.order')),
            ],
            options={
                'ordering': ('order_id', 'attempt_number'),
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
                ('attempt', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='payment_events', to='catalog.paymentattempt')),
                ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_events', to='catalog.order')),
            ],
            options={
                'ordering': ('received_at', 'id'),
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
                ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='refunds', to='catalog.order')),
                ('payment_event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='refunds', to='catalog.paymentevent')),
                ('requested_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='requested_order_refunds', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('created_at', 'id'),
            },
        ),
        migrations.AddConstraint(
            model_name='paymentattempt',
            constraint=models.UniqueConstraint(fields=('order', 'attempt_number'), name='cat_payatt_order_num_uniq'),
        ),
        migrations.AddConstraint(
            model_name='paymentattempt',
            constraint=models.UniqueConstraint(condition=Q(provider_order_id__isnull=False), fields=('provider', 'provider_order_id'), name='cat_payatt_provider_order_uniq'),
        ),
        migrations.AddConstraint(
            model_name='paymentattempt',
            constraint=models.CheckConstraint(condition=Q(provider='razorpay'), name='cat_payatt_provider_valid'),
        ),
        migrations.AddConstraint(
            model_name='paymentattempt',
            constraint=models.CheckConstraint(condition=Q(attempt_number__gt=0), name='cat_payatt_number_positive'),
        ),
        migrations.AddConstraint(
            model_name='paymentattempt',
            constraint=models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_payatt_amount_positive'),
        ),
        migrations.AddConstraint(
            model_name='paymentattempt',
            constraint=models.CheckConstraint(condition=Q(currency='INR'), name='cat_payatt_currency_inr'),
        ),
        migrations.AddConstraint(
            model_name='paymentattempt',
            constraint=models.CheckConstraint(condition=Q(status__in=['pending', 'authorized', 'failed', 'captured']), name='cat_payatt_status_valid'),
        ),
        migrations.AddIndex(
            model_name='paymentattempt',
            index=models.Index(fields=['order', 'status'], name='cat_payatt_ord_stat_idx'),
        ),
        migrations.AddConstraint(
            model_name='paymentevent',
            constraint=models.UniqueConstraint(fields=('provider', 'provider_event_id'), name='cat_payevt_provider_evt_uniq'),
        ),
        migrations.AddConstraint(
            model_name='paymentevent',
            constraint=models.UniqueConstraint(fields=('provider', 'provider_capture_id'), name='cat_payevt_provider_cap_uniq'),
        ),
        migrations.AddConstraint(
            model_name='paymentevent',
            constraint=models.CheckConstraint(condition=Q(provider='razorpay'), name='cat_payevt_provider_valid'),
        ),
        migrations.AddConstraint(
            model_name='paymentevent',
            constraint=models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_payevt_amount_positive'),
        ),
        migrations.AddConstraint(
            model_name='paymentevent',
            constraint=models.CheckConstraint(condition=Q(currency='INR'), name='cat_payevt_currency_inr'),
        ),
        migrations.AddConstraint(
            model_name='paymentevent',
            constraint=models.CheckConstraint(condition=Q(processing_status__in=['inventory_committed', 'refund_pending', 'reconciliation_required']), name='cat_payevt_status_valid'),
        ),
        migrations.AddConstraint(
            model_name='paymentevent',
            constraint=models.CheckConstraint(condition=(~Q(processing_status='reconciliation_required') | ~Q(reconciliation_note='')), name='cat_payevt_recon_note'),
        ),
        migrations.AddIndex(
            model_name='paymentevent',
            index=models.Index(fields=['order', 'processing_status'], name='cat_payevt_ord_stat_idx'),
        ),
        migrations.AddConstraint(
            model_name='refund',
            constraint=models.UniqueConstraint(condition=Q(provider_refund_id__isnull=False), fields=('provider', 'provider_refund_id'), name='cat_refund_provider_id_uniq'),
        ),
        migrations.AddConstraint(
            model_name='refund',
            constraint=models.CheckConstraint(condition=Q(provider='razorpay'), name='cat_refund_provider_valid'),
        ),
        migrations.AddConstraint(
            model_name='refund',
            constraint=models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_refund_amount_positive'),
        ),
        migrations.AddConstraint(
            model_name='refund',
            constraint=models.CheckConstraint(condition=Q(currency='INR'), name='cat_refund_currency_inr'),
        ),
        migrations.AddConstraint(
            model_name='refund',
            constraint=models.CheckConstraint(condition=Q(status__in=['requested', 'processing', 'succeeded', 'failed']), name='cat_refund_status_valid'),
        ),
        migrations.AddConstraint(
            model_name='refund',
            constraint=models.CheckConstraint(condition=Q(reason_code__in=['late_capture', 'additional_capture', 'order_cancelled']), name='cat_refund_reason_valid'),
        ),
        migrations.AddConstraint(
            model_name='refund',
            constraint=models.CheckConstraint(condition=((Q(status='succeeded', completed_at__isnull=False, provider_refund_id__isnull=False) & ~Q(provider_refund_id='')) | (~Q(status='succeeded') & Q(completed_at__isnull=True))), name='cat_refund_completion_valid'),
        ),
        migrations.AddIndex(
            model_name='refund',
            index=models.Index(fields=['order', 'status'], name='cat_refund_ord_stat_idx'),
        ),
        migrations.RunPython(backfill_existing_payment_records, prevent_reverse_payment_ledger),
    ]
