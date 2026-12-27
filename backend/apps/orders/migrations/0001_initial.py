import uuid
from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import F, Q


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('accounts', '0009_user_google_subject'),
        ('catalog', '0014_product_discounts_order_price_snapshots'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='Order',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('order_number', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('customer', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='orders', to=settings.AUTH_USER_MODEL)),
                        ('delivery_address', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='orders', to='accounts.address')),
                        ('customer_name_snapshot', models.CharField(max_length=150)),
                        ('customer_mobile_snapshot', models.CharField(max_length=20)),
                        ('delivery_address_line_1_snapshot', models.CharField(max_length=255)),
                        ('delivery_address_line_2_snapshot', models.CharField(blank=True, max_length=255)),
                        ('delivery_city_snapshot', models.CharField(max_length=100)),
                        ('delivery_state_snapshot', models.CharField(max_length=100)),
                        ('delivery_postal_code_snapshot', models.CharField(max_length=20)),
                        ('delivery_country_snapshot', models.CharField(max_length=100)),
                        ('status', models.CharField(choices=[('pending_payment', 'Pending payment'), ('confirmed', 'Confirmed'), ('processing', 'Processing'), ('shipped', 'Shipped'), ('out_for_delivery', 'Out for delivery'), ('delivered', 'Delivered'), ('cancelled', 'Cancelled'), ('expired', 'Expired')], default='pending_payment', max_length=32)),
                        ('payment_method', models.CharField(choices=[('razorpay', 'Razorpay'), ('cod', 'Cash on delivery')], max_length=12)),
                        ('payment_status', models.CharField(choices=[('pending', 'Pending'), ('authorized', 'Authorized'), ('paid', 'Paid'), ('failed', 'Failed'), ('refund_pending', 'Refund pending'), ('partially_refunded', 'Partially refunded'), ('refunded', 'Refunded')], max_length=24)),
                        ('currency', models.CharField(default='INR', max_length=3)),
                        ('items_subtotal_inclusive', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('shipping_amount_inclusive', models.DecimalField(decimal_places=2, default=Decimal('0.00'), max_digits=16)),
                        ('payable_total_inclusive', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('cancellation_reason', models.TextField(blank=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('confirmed_at', models.DateTimeField(blank=True, null=True)),
                        ('shipped_at', models.DateTimeField(blank=True, null=True)),
                        ('out_for_delivery_at', models.DateTimeField(blank=True, null=True)),
                        ('delivered_at', models.DateTimeField(blank=True, null=True)),
                        ('cancelled_at', models.DateTimeField(blank=True, null=True)),
                        ('expired_at', models.DateTimeField(blank=True, null=True)),
                        ('cod_collected_at', models.DateTimeField(blank=True, null=True)),
                        ('cod_collected_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='cod_collections', to=settings.AUTH_USER_MODEL)),
                        ('cod_collection_idempotency_key', models.UUIDField(blank=True, editable=False, null=True, unique=True)),
                        ('payment_verification_reference', models.CharField(blank=True, editable=False, max_length=128, null=True, unique=True)),
                        ('payment_verified_at', models.DateTimeField(blank=True, editable=False, null=True)),
                    ],
                    options={
                        'db_table': 'catalog_order',
                        'ordering': ('-created_at', '-id'),
                        'indexes': [
                            models.Index(fields=['customer', '-created_at'], name='cat_order_cust_created_idx'),
                            models.Index(fields=['status', 'created_at'], name='cat_order_status_created_idx'),
                        ],
                        'constraints': [
                            models.CheckConstraint(condition=Q(items_subtotal_inclusive__gte=Decimal('0.00'), shipping_amount_inclusive__gte=Decimal('0.00'), payable_total_inclusive__gte=Decimal('0.00')), name='catalog_order_amounts_nonnegative'),
                            models.CheckConstraint(condition=Q(payable_total_inclusive=F('items_subtotal_inclusive') + F('shipping_amount_inclusive')), name='catalog_order_total_matches_parts'),
                            models.CheckConstraint(condition=~Q(payment_method='cod') | Q(payable_total_inclusive__lte=Decimal('10000.00')), name='catalog_order_cod_total_limit'),
                            models.CheckConstraint(condition=~Q(status='cancelled') | Q(cancellation_reason__regex=r'\S'), name='catalog_order_cancel_reason_required'),
                            models.CheckConstraint(condition=(Q(status__in=['confirmed', 'processing', 'shipped', 'out_for_delivery', 'delivered'], confirmed_at__isnull=False) | Q(status__in=['pending_payment', 'expired'], confirmed_at__isnull=True) | Q(status='cancelled')), name='catalog_order_confirmed_at_consistent'),
                            models.CheckConstraint(condition=~Q(payment_method='cod') | Q(status__in=['confirmed', 'processing', 'shipped', 'out_for_delivery', 'delivered', 'cancelled'], confirmed_at__isnull=False), name='catalog_order_cod_confirmed'),
                            models.CheckConstraint(condition=Q(currency='INR'), name='catalog_order_currency_inr'),
                            models.CheckConstraint(condition=Q(status__in=['pending_payment', 'confirmed', 'processing', 'shipped', 'out_for_delivery', 'delivered', 'cancelled', 'expired']), name='catalog_order_status_valid'),
                            models.CheckConstraint(condition=Q(payment_method__in=['razorpay', 'cod']), name='catalog_order_payment_method_valid'),
                            models.CheckConstraint(condition=~Q(payment_method='razorpay', payment_status='pending') | Q(status__in=['pending_payment', 'cancelled', 'expired']), name='catalog_order_online_unpaid_status'),
                            models.CheckConstraint(condition=(~Q(payment_method='razorpay') | (Q(status__in=['pending_payment', 'expired', 'cancelled'], payment_status__in=['pending', 'authorized', 'failed', 'refund_pending', 'refunded']) | Q(status__in=['confirmed', 'processing', 'shipped', 'out_for_delivery', 'delivered', 'cancelled'], payment_status__in=['paid', 'refund_pending', 'partially_refunded', 'refunded'], payment_verification_reference__isnull=False, payment_verified_at__isnull=False))), name='catalog_order_online_payment_state'),
                            models.CheckConstraint(condition=(Q(payment_method='razorpay', payment_status__in=['paid', 'refund_pending', 'partially_refunded', 'refunded'], payment_verification_reference__isnull=False, payment_verified_at__isnull=False) | Q(payment_method='razorpay', payment_status__in=['pending', 'authorized', 'failed'], payment_verification_reference__isnull=True, payment_verified_at__isnull=True) | Q(payment_method='cod', payment_verification_reference__isnull=True, payment_verified_at__isnull=True)), name='catalog_order_payment_verification_consistent'),
                            models.CheckConstraint(condition=Q(payment_status__in=['pending', 'authorized', 'paid', 'failed', 'refund_pending', 'partially_refunded', 'refunded']), name='catalog_order_payment_status_valid'),
                            models.CheckConstraint(condition=(Q(payment_method='razorpay', cod_collected_at__isnull=True, cod_collected_by__isnull=True, cod_collection_idempotency_key__isnull=True) | Q(payment_method='cod', payment_status='pending', cod_collected_at__isnull=True, cod_collected_by__isnull=True, cod_collection_idempotency_key__isnull=True) | Q(payment_method='cod', payment_status__in=['paid', 'refund_pending', 'partially_refunded', 'refunded'], cod_collected_at__isnull=False, cod_collected_by__isnull=False, cod_collection_idempotency_key__isnull=False)), name='catalog_order_cod_collection_consistent'),
                            models.CheckConstraint(condition=(~Q(customer_name_snapshot='') & ~Q(customer_mobile_snapshot='') & ~Q(delivery_address_line_1_snapshot='') & ~Q(delivery_city_snapshot='') & ~Q(delivery_state_snapshot='') & ~Q(delivery_postal_code_snapshot='') & ~Q(delivery_country_snapshot='')), name='catalog_order_snapshots_required'),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='OrderItem',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('product_name_snapshot', models.CharField(max_length=200)),
                        ('original_unit_price_inclusive', models.DecimalField(decimal_places=2, max_digits=12)),
                        ('discount_percentage_snapshot', models.DecimalField(decimal_places=2, max_digits=5)),
                        ('unit_price_inclusive', models.DecimalField(decimal_places=2, max_digits=12)),
                        ('quantity', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(99)])),
                        ('line_total_inclusive', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='items', to='orders.order')),
                        ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='order_items', to='catalog.product')),
                    ],
                    options={
                        'db_table': 'catalog_orderitem',
                        'ordering': ('id',),
                        'constraints': [
                            models.UniqueConstraint(fields=('order', 'product'), name='catalog_orderitem_order_product_uniq'),
                            models.CheckConstraint(condition=Q(quantity__gt=0, quantity__lte=99), name='catalog_orderitem_quantity_range'),
                            models.CheckConstraint(condition=Q(original_unit_price_inclusive__gt=Decimal('0.00')), name='cat_oi_orig_price_pos'),
                            models.CheckConstraint(condition=Q(discount_percentage_snapshot__gte=Decimal('0.00'), discount_percentage_snapshot__lte=Decimal('99.00')), name='cat_oi_discount_range'),
                            models.CheckConstraint(condition=Q(unit_price_inclusive__gt=Decimal('0.00')), name='catalog_orderitem_unit_price_positive'),
                            models.CheckConstraint(condition=Q(line_total_inclusive=F('unit_price_inclusive') * F('quantity')), name='catalog_orderitem_total_matches_qty'),
                            models.CheckConstraint(condition=~Q(product_name_snapshot=''), name='catalog_orderitem_name_nonempty'),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='OrderStatusHistory',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('previous_status', models.CharField(blank=True, choices=[('pending_payment', 'Pending payment'), ('confirmed', 'Confirmed'), ('processing', 'Processing'), ('shipped', 'Shipped'), ('out_for_delivery', 'Out for delivery'), ('delivered', 'Delivered'), ('cancelled', 'Cancelled'), ('expired', 'Expired')], max_length=32, null=True)),
                        ('new_status', models.CharField(choices=[('pending_payment', 'Pending payment'), ('confirmed', 'Confirmed'), ('processing', 'Processing'), ('shipped', 'Shipped'), ('out_for_delivery', 'Out for delivery'), ('delivered', 'Delivered'), ('cancelled', 'Cancelled'), ('expired', 'Expired')], max_length=32)),
                        ('actor_type', models.CharField(choices=[('customer', 'Customer'), ('admin', 'Admin'), ('system', 'System'), ('provider', 'Payment provider')], max_length=12)),
                        ('reason_code', models.CharField(max_length=80)),
                        ('reason', models.TextField(blank=True)),
                        ('requested_payment_status', models.CharField(blank=True, choices=[('pending', 'Pending'), ('authorized', 'Authorized'), ('paid', 'Paid'), ('failed', 'Failed'), ('refund_pending', 'Refund pending'), ('partially_refunded', 'Partially refunded'), ('refunded', 'Refunded')], max_length=24, null=True)),
                        ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='order_status_changes', to=settings.AUTH_USER_MODEL)),
                        ('order', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='status_history', to='orders.order')),
                    ],
                    options={
                        'db_table': 'catalog_orderstatushistory',
                        'ordering': ('created_at', 'id'),
                        'indexes': [models.Index(fields=['order', 'created_at'], name='cat_orderhist_order_time_idx')],
                        'constraints': [
                            models.CheckConstraint(condition=~Q(new_status='cancelled') | Q(reason__regex=r'\S'), name='catalog_orderhistory_cancel_reason'),
                            models.CheckConstraint(condition=Q(requested_payment_status__isnull=True) | Q(requested_payment_status__in=['pending', 'authorized', 'paid', 'failed', 'refund_pending', 'partially_refunded', 'refunded']), name='catalog_orderhistory_payment_status_valid'),
                            models.CheckConstraint(condition=Q(new_status__in=['pending_payment', 'confirmed', 'processing', 'shipped', 'out_for_delivery', 'delivered', 'cancelled', 'expired']), name='catalog_orderhistory_new_status_valid'),
                            models.CheckConstraint(condition=Q(previous_status__isnull=True) | Q(previous_status__in=['pending_payment', 'confirmed', 'processing', 'shipped', 'out_for_delivery', 'delivered', 'cancelled', 'expired']), name='catalog_orderhistory_previous_status_valid'),
                            models.CheckConstraint(condition=Q(actor_type__in=['customer', 'admin', 'system', 'provider']), name='catalog_orderhistory_actor_type_valid'),
                            models.CheckConstraint(condition=~Q(actor_type__in=('system', 'provider')) | Q(actor__isnull=True), name='catalog_orderhistory_system_no_actor'),
                            models.CheckConstraint(condition=~Q(actor_type__in=('customer', 'admin')) | Q(actor__isnull=False), name='catalog_orderhistory_user_has_actor'),
                        ],
                    },
                ),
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
    ]
