from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def _transfer_content_types(apps, schema_editor, source_label, target_label):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    content_types = ContentType.objects.using(schema_editor.connection.alias)
    model_names = ('checkoutintent', 'checkoutintentitem')

    source_models = set(content_types.filter(
        app_label=source_label,
        model__in=model_names,
    ).values_list('model', flat=True))
    target_models = set(content_types.filter(
        app_label=target_label,
        model__in=model_names,
    ).values_list('model', flat=True))
    conflicts = sorted(source_models & target_models)
    if conflicts:
        names = ', '.join(conflicts)
        raise RuntimeError(
            f'Both {source_label} and {target_label} ContentTypes exist for {names}; '
            'reconcile them before transferring identity.'
        )

    if source_models:
        content_types.filter(
            app_label=source_label,
            model__in=source_models,
        ).update(app_label=target_label)


def transfer_checkout_content_types(apps, schema_editor):
    _transfer_content_types(apps, schema_editor, 'orders', 'checkout')


def restore_checkout_content_types(apps, schema_editor):
    _transfer_content_types(apps, schema_editor, 'checkout', 'orders')


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ('addresses', '0002_transfer_address_content_type'),
        ('catalog', '0019_transfer_category_state'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('orders', '0004_transfer_address_relationship_state'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='CheckoutIntent',
                    fields=[
                        (
                            'id',
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name='ID',
                            ),
                        ),
                        ('customer_name_snapshot', models.CharField(max_length=150)),
                        ('customer_mobile_snapshot', models.CharField(max_length=20)),
                        ('delivery_address_line_1_snapshot', models.CharField(max_length=255)),
                        ('delivery_address_line_2_snapshot', models.CharField(blank=True, max_length=255)),
                        ('delivery_city_snapshot', models.CharField(max_length=100)),
                        ('delivery_state_snapshot', models.CharField(max_length=100)),
                        ('delivery_postal_code_snapshot', models.CharField(max_length=20)),
                        ('delivery_country_snapshot', models.CharField(max_length=100)),
                        (
                            'payment_method',
                            models.CharField(
                                choices=[('razorpay', 'Razorpay'), ('wallet', 'Wallet')],
                                max_length=12,
                            ),
                        ),
                        ('currency', models.CharField(default='INR', max_length=3)),
                        ('items_subtotal_inclusive', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('coupon_code_snapshot', models.CharField(blank=True, max_length=64)),
                        (
                            'coupon_discount_inclusive',
                            models.DecimalField(
                                decimal_places=2,
                                default=Decimal('0.00'),
                                max_digits=16,
                            ),
                        ),
                        ('shipping_amount_inclusive', models.DecimalField(decimal_places=2, max_digits=16)),
                        (
                            'wallet_amount_inclusive',
                            models.DecimalField(
                                decimal_places=2,
                                default=Decimal('0.00'),
                                max_digits=16,
                            ),
                        ),
                        (
                            'razorpay_amount_inclusive',
                            models.DecimalField(
                                decimal_places=2,
                                default=Decimal('0.00'),
                                max_digits=16,
                            ),
                        ),
                        (
                            'status',
                            models.CharField(
                                choices=[
                                    ('active', 'Active'),
                                    ('expired', 'Explicitly expired by customer'),
                                    ('fulfilled', 'Fulfilled as an Order'),
                                    ('wallet_credited', 'Capture credited to Wallet'),
                                    ('stock_unavailable', 'Stock unavailable before Wallet payment'),
                                ],
                                default='active',
                                max_length=20,
                            ),
                        ),
                        ('idempotency_key', models.UUIDField(unique=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('resolved_at', models.DateTimeField(blank=True, null=True)),
                        (
                            'delivery_address',
                            models.ForeignKey(
                                blank=True,
                                null=True,
                                on_delete=django.db.models.deletion.SET_NULL,
                                related_name='checkout_intents',
                                to='addresses.address',
                            ),
                        ),
                        (
                            'customer',
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name='checkout_intents',
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                    ],
                    options={
                        'db_table': 'orders_checkoutintent',
                        'ordering': ('-created_at', '-id'),
                        'constraints': [
                            models.CheckConstraint(
                                condition=models.Q(
                                    items_subtotal_inclusive__gte=0,
                                    coupon_discount_inclusive__gte=0,
                                    shipping_amount_inclusive__gte=0,
                                    wallet_amount_inclusive__gte=0,
                                    razorpay_amount_inclusive__gte=0,
                                ),
                                name='orders_intent_amounts_nonnegative',
                            ),
                            models.CheckConstraint(
                                condition=models.Q(
                                    coupon_discount_inclusive__lte=models.F('items_subtotal_inclusive')
                                ),
                                name='orders_intent_coupon_lte_subtotal',
                            ),
                            models.CheckConstraint(
                                condition=models.Q(
                                    razorpay_amount_inclusive=(
                                        models.F('items_subtotal_inclusive')
                                        + models.F('shipping_amount_inclusive')
                                        - models.F('coupon_discount_inclusive')
                                        - models.F('wallet_amount_inclusive')
                                    )
                                ),
                                name='orders_intent_tenders_match_total',
                            ),
                            models.CheckConstraint(
                                condition=(
                                    models.Q(status='active', resolved_at__isnull=True)
                                    | models.Q(
                                        status__in=[
                                            'expired',
                                            'fulfilled',
                                            'wallet_credited',
                                            'stock_unavailable',
                                        ],
                                        resolved_at__isnull=False,
                                    )
                                ),
                                name='orders_intent_resolution_consistent',
                            ),
                            models.CheckConstraint(
                                condition=(
                                    models.Q(
                                        payment_method='razorpay',
                                        razorpay_amount_inclusive__gt=0,
                                    )
                                    | models.Q(
                                        payment_method='wallet',
                                        razorpay_amount_inclusive=0,
                                        wallet_amount_inclusive__gt=0,
                                    )
                                ),
                                name='orders_intent_payment_method_valid',
                            ),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='CheckoutIntentItem',
                    fields=[
                        (
                            'id',
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name='ID',
                            ),
                        ),
                        ('cart_item_id_snapshot', models.PositiveBigIntegerField(blank=True, null=True)),
                        ('product_name_snapshot', models.CharField(max_length=255)),
                        (
                            'original_unit_price_inclusive',
                            models.DecimalField(decimal_places=2, max_digits=12),
                        ),
                        (
                            'discount_percentage_snapshot',
                            models.DecimalField(
                                decimal_places=2,
                                default=Decimal('0.00'),
                                max_digits=5,
                            ),
                        ),
                        (
                            'offer_discount_inclusive_snapshot',
                            models.DecimalField(
                                decimal_places=2,
                                default=Decimal('0.00'),
                                editable=False,
                                max_digits=12,
                            ),
                        ),
                        (
                            'offer_id_snapshot',
                            models.PositiveBigIntegerField(blank=True, editable=False, null=True),
                        ),
                        (
                            'offer_name_snapshot',
                            models.CharField(blank=True, editable=False, max_length=120),
                        ),
                        ('unit_price_inclusive', models.DecimalField(decimal_places=2, max_digits=12)),
                        (
                            'quantity',
                            models.PositiveIntegerField(
                                validators=[
                                    django.core.validators.MinValueValidator(1),
                                    django.core.validators.MaxValueValidator(99),
                                ],
                            ),
                        ),
                        ('line_total_inclusive', models.DecimalField(decimal_places=2, max_digits=16)),
                        (
                            'intent',
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name='items',
                                to='checkout.checkoutintent',
                            ),
                        ),
                        (
                            'product',
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name='checkout_intent_items',
                                to='catalog.product',
                            ),
                        ),
                    ],
                    options={
                        'db_table': 'orders_checkoutintentitem',
                        'ordering': ('product_id', 'id'),
                        'constraints': [
                            models.UniqueConstraint(
                                fields=('intent', 'product'),
                                name='orders_intent_item_product_uniq',
                            ),
                            models.CheckConstraint(
                                condition=models.Q(quantity__gt=0),
                                name='orders_intent_item_qty_positive',
                            ),
                            models.CheckConstraint(
                                condition=models.Q(
                                    line_total_inclusive=(
                                        models.F('unit_price_inclusive') * models.F('quantity')
                                    )
                                ),
                                name='orders_intent_item_total_matches',
                            ),
                            models.CheckConstraint(
                                condition=models.Q(offer_discount_inclusive_snapshot__gte=0),
                                name='orders_intent_offer_discount_nonnegative',
                            ),
                        ],
                    },
                ),
            ],
        ),
        migrations.RunPython(
            transfer_checkout_content_types,
            restore_checkout_content_types,
        ),
    ]
