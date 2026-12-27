import uuid
from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import F, Q


RETURN_REASON_CHOICES = (
    ('Damaged or defective', 'Damaged or defective'),
    ('Wrong item received', 'Wrong item received'),
    ('Missing parts', 'Missing parts'),
    ('Item not as described', 'Item not as described'),
    ('No longer needed', 'No longer needed'),
    ('Other', 'Other'),
)


class Migration(migrations.Migration):

    dependencies = [
        ('returns_refunds', '0001_initial'),
        ('orders', '0007_allow_wallet_order_refund_statuses'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ReturnRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(choices=[('pending_review', 'Pending Admin review'), ('approved', 'Approved'), ('rejected', 'Rejected')], default='pending_review', max_length=24)),
                ('currency', models.CharField(default='INR', max_length=3)),
                ('product_refund_amount', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=16)),
                ('shipping_refund_amount', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=16)),
                ('refund_amount', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=16)),
                ('wallet_credited', models.BooleanField(default=False)),
                ('wallet_transaction_id', models.PositiveBigIntegerField(blank=True, null=True)),
                ('inspection_notes', models.TextField(blank=True)),
                ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ('requested_at', models.DateTimeField(auto_now_add=True)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('rejection_reason', models.TextField(blank=True)),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='return_requests', to=settings.AUTH_USER_MODEL)),
                ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='decided_return_requests', to=settings.AUTH_USER_MODEL)),
                ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='return_request', to='orders.order')),
            ],
            options={
                'db_table': 'returns_refunds_returnrequest',
                'ordering': ('-requested_at', '-id'),
                'indexes': [
                    models.Index(fields=['status', 'requested_at'], name='retreq_status_time_idx'),
                ],
                'constraints': [
                    models.CheckConstraint(
                        condition=Q(
                            product_refund_amount__gte=Decimal('0.00'),
                            shipping_refund_amount__gte=Decimal('0.00'),
                            refund_amount__gte=Decimal('0.00'),
                        ),
                        name='retreq_amounts_nonnegative',
                    ),
                    models.CheckConstraint(
                        condition=Q(refund_amount=F('product_refund_amount') + F('shipping_refund_amount')),
                        name='retreq_refund_matches_parts',
                    ),
                    models.CheckConstraint(condition=Q(currency='INR'), name='retreq_currency_inr'),
                    models.CheckConstraint(
                        condition=Q(status__in=['pending_review', 'approved', 'rejected']),
                        name='retreq_status_valid',
                    ),
                    models.CheckConstraint(
                        condition=(
                            Q(
                                status='pending_review',
                                decided_at__isnull=True,
                                decided_by__isnull=True,
                                rejection_reason='',
                                wallet_credited=False,
                            )
                            | Q(
                                status='approved',
                                decided_at__isnull=False,
                                decided_by__isnull=False,
                                rejection_reason='',
                            )
                            | (
                                Q(
                                    status='rejected',
                                    decided_at__isnull=False,
                                    decided_by__isnull=False,
                                    refund_amount=Decimal('0.00'),
                                    wallet_credited=False,
                                ) & Q(rejection_reason__regex=r'\S')
                            )
                        ),
                        name='retreq_decision_valid',
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name='ReturnRequestItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('requested_quantity', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)])),
                ('reason', models.CharField(choices=RETURN_REASON_CHOICES, max_length=64)),
                ('explanation', models.TextField(blank=True)),
                ('accepted_quantity', models.PositiveIntegerField(default=0)),
                ('rejected_quantity', models.PositiveIntegerField(default=0)),
                ('saleable_quantity', models.PositiveIntegerField(default=0)),
                ('is_saleable', models.BooleanField(default=False)),
                ('inventory_restored', models.BooleanField(default=False)),
                ('refund_amount', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=16)),
                ('order_item', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='return_request_items', to='orders.orderitem')),
                ('return_request', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='items', to='returns_refunds.returnrequest')),
            ],
            options={
                'db_table': 'returns_refunds_returnrequestitem',
                'ordering': ('id',),
                'constraints': [
                    models.UniqueConstraint(
                        fields=('return_request', 'order_item'),
                        name='retreqitem_request_orderitem_uniq',
                    ),
                    models.CheckConstraint(condition=Q(requested_quantity__gt=0), name='retreqitem_requested_qty_pos'),
                    models.CheckConstraint(
                        condition=Q(
                            accepted_quantity__lte=F('requested_quantity'),
                            rejected_quantity__lte=F('requested_quantity'),
                        ),
                        name='retreqitem_outcome_qty_range',
                    ),
                    models.CheckConstraint(
                        condition=Q(accepted_quantity=F('requested_quantity') - F('rejected_quantity'))
                        | Q(accepted_quantity=0, rejected_quantity=0),
                        name='retreqitem_qty_sum_valid',
                    ),
                    models.CheckConstraint(
                        condition=Q(saleable_quantity__lte=F('accepted_quantity')),
                        name='retreqitem_saleable_lte_accepted',
                    ),
                    models.CheckConstraint(
                        condition=~Q(reason='Other') | Q(explanation__regex=r'\S'),
                        name='retreqitem_other_expl_required',
                    ),
                    models.CheckConstraint(condition=Q(refund_amount__gte=Decimal('0.00')), name='retreqitem_refund_nonneg'),
                ],
            },
        ),
    ]
