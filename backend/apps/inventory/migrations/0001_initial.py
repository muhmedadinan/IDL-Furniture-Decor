import uuid

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import F, Q


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('accounts', '0009_user_google_subject'),
        ('catalog', '0015_transfer_order_models'),
        ('orders', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='InventoryReservation',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('quantity', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(99)])),
                        ('status', models.CharField(choices=[('active', 'Active'), ('committed', 'Committed'), ('released', 'Released'), ('expired', 'Expired')], default='active', max_length=12)),
                        ('expires_at', models.DateTimeField()),
                        ('resolved_at', models.DateTimeField(blank=True, null=True)),
                        ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('order_item', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='inventory_reservation', to='orders.orderitem')),
                    ],
                    options={
                        'db_table': 'catalog_inventoryreservation',
                        'ordering': ('expires_at', 'id'),
                        'indexes': [
                            models.Index(fields=['status', 'expires_at'], name='cat_inv_res_status_exp_idx'),
                        ],
                        'constraints': [
                            models.CheckConstraint(condition=Q(('quantity__gt', 0), ('quantity__lte', 99)), name='catalog_inv_res_quantity_range'),
                            models.CheckConstraint(condition=Q(('status__in', ['active', 'committed', 'released', 'expired'])), name='catalog_inv_res_status_valid'),
                            models.CheckConstraint(condition=Q(('expires_at__gt', F('created_at'))), name='catalog_inv_res_expiry_after_create'),
                            models.CheckConstraint(condition=Q(Q(('status', 'active'), ('resolved_at__isnull', True)), Q(Q(('status', 'active'), _negated=True), ('resolved_at__isnull', False)), _connector='OR'), name='catalog_inv_res_resolution_consistent'),
                        ],
                    },
                ),
                migrations.CreateModel(
                    name='InventoryMovement',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('movement_type', models.CharField(choices=[('stock_receipt', 'Stock receipt'), ('stock_adjustment', 'Stock adjustment'), ('sale_commit', 'Sale committed'), ('sale_restore', 'Sale restored'), ('reservation_hold', 'Reservation held'), ('reservation_release', 'Reservation released'), ('reservation_commit', 'Reservation committed'), ('quarantine', 'Moved to quarantine'), ('quarantine_release', 'Released from quarantine'), ('non_saleable', 'Moved to non-saleable stock'), ('non_saleable_release', 'Released from non-saleable stock')], max_length=24)),
                        ('quantity', models.PositiveIntegerField(validators=[django.core.validators.MinValueValidator(1)])),
                        ('physical_delta', models.IntegerField(default=0)),
                        ('reserved_delta', models.IntegerField(default=0)),
                        ('quarantined_delta', models.IntegerField(default=0)),
                        ('non_saleable_delta', models.IntegerField(default=0)),
                        ('reason_code', models.CharField(max_length=80)),
                        ('reason', models.TextField(blank=True)),
                        ('idempotency_key', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='inventory_movements', to=settings.AUTH_USER_MODEL)),
                        ('order_item', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='inventory_movements', to='orders.orderitem')),
                        ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='inventory_movements', to='catalog.product')),
                        ('reservation', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='movements', to='inventory.inventoryreservation')),
                    ],
                    options={
                        'db_table': 'catalog_inventorymovement',
                        'ordering': ('created_at', 'id'),
                        'indexes': [
                            models.Index(fields=['product', 'created_at'], name='cat_inv_move_product_time_idx'),
                            models.Index(fields=['order_item', 'movement_type'], name='cat_inv_move_item_type_idx'),
                        ],
                        'constraints': [
                            models.CheckConstraint(condition=Q(('quantity__gt', 0)), name='catalog_inv_move_quantity_positive'),
                            models.CheckConstraint(condition=Q(('movement_type__in', ['stock_receipt', 'stock_adjustment', 'sale_commit', 'sale_restore', 'reservation_hold', 'reservation_release', 'reservation_commit', 'quarantine', 'quarantine_release', 'non_saleable', 'non_saleable_release'])), name='catalog_inv_move_type_valid'),
                            models.CheckConstraint(condition=~Q(physical_delta=0, reserved_delta=0, quarantined_delta=0, non_saleable_delta=0), name='catalog_inv_move_nonzero_delta'),
                            models.CheckConstraint(
                                condition=(
                                    (Q(movement_type='stock_receipt') & Q(physical_delta=F('quantity')) & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                                    | (Q(movement_type='stock_adjustment') & Q(physical_delta=-F('quantity')) & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                                    | (Q(movement_type='sale_commit') & Q(physical_delta=-F('quantity')) & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                                    | (Q(movement_type='sale_restore') & Q(physical_delta=F('quantity')) & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                                    | (Q(movement_type='reservation_hold') & Q(physical_delta=0, reserved_delta=F('quantity')) & Q(quarantined_delta=0, non_saleable_delta=0))
                                    | (Q(movement_type='reservation_release') & Q(physical_delta=0, reserved_delta=-F('quantity')) & Q(quarantined_delta=0, non_saleable_delta=0))
                                    | (Q(movement_type='reservation_commit') & Q(physical_delta=-F('quantity'), reserved_delta=-F('quantity')) & Q(quarantined_delta=0, non_saleable_delta=0))
                                    | (Q(movement_type='quarantine') & Q(physical_delta=0, reserved_delta=0) & Q(quarantined_delta=F('quantity'), non_saleable_delta=0))
                                    | (Q(movement_type='quarantine_release') & Q(physical_delta=0, reserved_delta=0) & Q(quarantined_delta=-F('quantity'), non_saleable_delta=0))
                                    | (Q(movement_type='non_saleable') & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0) & Q(non_saleable_delta=F('quantity')))
                                    | (Q(movement_type='non_saleable_release') & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0) & Q(non_saleable_delta=-F('quantity')))
                                ),
                                name='catalog_inv_move_delta_type',
                            ),
                            models.CheckConstraint(
                                condition=(
                                    (Q(movement_type__in=('stock_receipt', 'stock_adjustment', 'quarantine', 'quarantine_release', 'non_saleable', 'non_saleable_release'), order_item__isnull=True, reservation__isnull=True))
                                    | (Q(movement_type='sale_commit') & Q(order_item__isnull=False, reservation__isnull=True))
                                    | (Q(movement_type='sale_restore') & Q(order_item__isnull=False))
                                    | (Q(movement_type__in=('reservation_hold', 'reservation_release', 'reservation_commit')) & Q(order_item__isnull=False, reservation__isnull=False))
                                ),
                                name='catalog_inv_move_links_valid',
                            ),
                            models.UniqueConstraint(condition=Q(('movement_type__in', ('sale_commit', 'reservation_commit'))), fields=('order_item',), name='catalog_inv_move_item_once'),
                            models.UniqueConstraint(condition=Q(('movement_type', 'sale_restore')), fields=('order_item',), name='catalog_inv_move_restore_once'),
                            models.UniqueConstraint(condition=Q(('movement_type__in', ('reservation_hold', 'reservation_release', 'reservation_commit'))), fields=('reservation', 'movement_type'), name='catalog_inv_move_res_once'),
                        ],
                    },
                ),
            ],
        ),
    ]
