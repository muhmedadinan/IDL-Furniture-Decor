from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0008_inventorymovement_catalog_inv_move_delta_type_and_more'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='inventorymovement',
            name='catalog_inv_move_type_valid',
        ),
        migrations.RemoveConstraint(
            model_name='inventorymovement',
            name='catalog_inv_move_delta_type',
        ),
        migrations.RemoveConstraint(
            model_name='inventorymovement',
            name='catalog_inv_move_links_valid',
        ),
        migrations.AlterField(
            model_name='inventorymovement',
            name='movement_type',
            field=models.CharField(
                choices=[
                    ('stock_receipt', 'Stock receipt'),
                    ('stock_adjustment', 'Stock adjustment'),
                    ('sale_commit', 'Sale committed'),
                    ('sale_restore', 'Sale restored'),
                    ('reservation_hold', 'Reservation held'),
                    ('reservation_release', 'Reservation released'),
                    ('reservation_commit', 'Reservation committed'),
                    ('quarantine', 'Moved to quarantine'),
                    ('quarantine_release', 'Released from quarantine'),
                    ('non_saleable', 'Moved to non-saleable stock'),
                    ('non_saleable_release', 'Released from non-saleable stock'),
                ],
                max_length=24,
            ),
        ),
        migrations.AddConstraint(
            model_name='inventorymovement',
            constraint=models.CheckConstraint(
                condition=Q(movement_type__in=[
                    'stock_receipt', 'stock_adjustment', 'sale_commit',
                    'sale_restore', 'reservation_hold', 'reservation_release',
                    'reservation_commit', 'quarantine', 'quarantine_release',
                    'non_saleable', 'non_saleable_release',
                ]),
                name='catalog_inv_move_type_valid',
            ),
        ),
        migrations.AddConstraint(
            model_name='inventorymovement',
            constraint=models.CheckConstraint(
                condition=(
                    (Q(movement_type='stock_receipt')
                     & Q(physical_delta=models.F('quantity'))
                     & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='stock_adjustment')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='sale_commit')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='sale_restore')
                       & Q(physical_delta=models.F('quantity'))
                       & Q(reserved_delta=0, quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_hold')
                       & Q(physical_delta=0, reserved_delta=models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_release')
                       & Q(physical_delta=0, reserved_delta=-models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='reservation_commit')
                       & Q(physical_delta=-models.F('quantity'))
                       & Q(reserved_delta=-models.F('quantity'))
                       & Q(quarantined_delta=0, non_saleable_delta=0))
                    | (Q(movement_type='quarantine')
                       & Q(physical_delta=0, reserved_delta=0)
                       & Q(quarantined_delta=models.F('quantity'), non_saleable_delta=0))
                    | (Q(movement_type='quarantine_release')
                       & Q(physical_delta=0, reserved_delta=0)
                       & Q(quarantined_delta=-models.F('quantity'), non_saleable_delta=0))
                    | (Q(movement_type='non_saleable')
                       & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0)
                       & Q(non_saleable_delta=models.F('quantity')))
                    | (Q(movement_type='non_saleable_release')
                       & Q(physical_delta=0, reserved_delta=0, quarantined_delta=0)
                       & Q(non_saleable_delta=-models.F('quantity')))
                ),
                name='catalog_inv_move_delta_type',
            ),
        ),
        migrations.AddConstraint(
            model_name='inventorymovement',
            constraint=models.CheckConstraint(
                condition=(
                    (Q(movement_type__in=(
                        'stock_receipt', 'stock_adjustment', 'quarantine',
                        'quarantine_release', 'non_saleable',
                        'non_saleable_release',
                    )) & Q(order_item__isnull=True, reservation__isnull=True))
                    | (Q(movement_type='sale_commit')
                       & Q(order_item__isnull=False, reservation__isnull=True))
                    | (Q(movement_type='sale_restore')
                       & Q(order_item__isnull=False))
                    | (Q(movement_type__in=(
                        'reservation_hold', 'reservation_release', 'reservation_commit',
                    )) & Q(order_item__isnull=False, reservation__isnull=False))
                ),
                name='catalog_inv_move_links_valid',
            ),
        ),
    ]
