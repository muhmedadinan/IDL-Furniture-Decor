import uuid
from decimal import Decimal

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0009_user_google_subject'),
        ('catalog', '0012_razorpay_webhook_operations'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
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
                ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='customer_refund_request', to='catalog.order')),
            ],
            options={
                'ordering': ('-requested_at', '-id'),
            },
        ),
        migrations.AddIndex(
            model_name='customerrefundrequest',
            index=models.Index(fields=['status', 'requested_at'], name='cat_creq_status_time_idx'),
        ),
        migrations.AddConstraint(
            model_name='customerrefundrequest',
            constraint=models.CheckConstraint(condition=Q(amount__gt=Decimal('0.00')), name='cat_creq_amount_positive'),
        ),
        migrations.AddConstraint(
            model_name='customerrefundrequest',
            constraint=models.CheckConstraint(condition=Q(currency='INR'), name='cat_creq_currency_inr'),
        ),
        migrations.AddConstraint(
            model_name='customerrefundrequest',
            constraint=models.CheckConstraint(condition=Q(status__in=['pending_review', 'approved', 'rejected']), name='cat_creq_status_valid'),
        ),
        migrations.AddConstraint(
            model_name='customerrefundrequest',
            constraint=models.CheckConstraint(condition=Q(source__in=['customer', 'admin']), name='cat_creq_source_valid'),
        ),
        migrations.AddConstraint(
            model_name='customerrefundrequest',
            constraint=models.CheckConstraint(condition=Q(reason__regex=r'\S'), name='cat_creq_reason_required'),
        ),
        migrations.AddConstraint(
            model_name='customerrefundrequest',
            constraint=models.CheckConstraint(
                condition=(
                    Q(status='pending_review', decided_at__isnull=True,
                      decided_by__isnull=True, rejection_reason='')
                    | Q(status='approved', decided_at__isnull=False,
                        decided_by__isnull=False, rejection_reason='')
                    | (Q(status='rejected', decided_at__isnull=False,
                         decided_by__isnull=False) & Q(rejection_reason__regex=r'\S'))
                ),
                name='cat_creq_decision_valid',
            ),
        ),
    ]
