from uuid import NAMESPACE_URL, uuid5

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import Sum, F
from django.utils import timezone


def release_legacy_reservations(apps, schema_editor):
    alias = schema_editor.connection.alias
    Reservation = apps.get_model('inventory', 'InventoryReservation')
    Movement = apps.get_model('inventory', 'InventoryMovement')
    Product = apps.get_model('catalog', 'Product')

    active = list(
        Reservation.objects.using(alias).filter(status='active')
        .order_by('order_item_id', 'pk')
        .values('pk', 'order_item_id', 'quantity')
    )
    if not active:
        return

    item_model = apps.get_model('orders', 'OrderItem')
    item_products = dict(
        item_model.objects.using(alias).filter(
            pk__in=[row['order_item_id'] for row in active],
        ).values_list('pk', 'product_id')
    )
    missing_items = sorted({row['order_item_id'] for row in active} - set(item_products))
    if missing_items:
        raise RuntimeError(
            f'Cannot retire reservations: missing OrderItem rows {missing_items!r}.'
        )

    product_totals = {}
    for row in active:
        product_id = item_products[row['order_item_id']]
        product_totals[product_id] = product_totals.get(product_id, 0) + row['quantity']

    reserved_products = Product.objects.using(alias).filter(reserved_quantity__gt=0).values_list(
        'pk', flat=True,
    )
    product_ids_to_check = sorted(set(product_totals) | set(reserved_products))
    locked_products = {
        product.pk: product
        for product in Product.objects.using(alias).select_for_update()
        .filter(pk__in=product_ids_to_check).order_by('pk')
    }
    if set(locked_products) != set(product_totals):
        missing_products = sorted(set(product_totals) - set(locked_products))
        raise RuntimeError(
            f'Cannot retire reservations: missing Product rows {missing_products!r}.'
        )
    for product_id, product in locked_products.items():
        reserved_units = product_totals.get(product_id, 0)
        if product.reserved_quantity != reserved_units:
            raise RuntimeError(
                'Cannot retire reservations: Product reserved_quantity does not '
                f'match the active reservation total for Product {product_id}.'
            )

    now = timezone.now()
    release_rows = []
    for row in active:
        product_id = item_products[row['order_item_id']]
        hold = Movement.objects.using(alias).filter(
            reservation_id=row['pk'], movement_type='reservation_hold',
        ).values('quantity', 'physical_delta', 'reserved_delta',
                 'quarantined_delta', 'non_saleable_delta').first()
        if hold != {
            'quantity': row['quantity'], 'physical_delta': 0,
            'reserved_delta': row['quantity'], 'quarantined_delta': 0,
            'non_saleable_delta': 0,
        }:
            raise RuntimeError(
                f'Cannot retire reservation {row["pk"]}: its matching hold movement is missing or inconsistent.'
            )
        if Movement.objects.using(alias).filter(
            reservation_id=row['pk'],
            movement_type__in=('reservation_release', 'reservation_commit'),
        ).exists():
            raise RuntimeError(
                f'Cannot retire reservation {row["pk"]}: a terminal movement already exists.'
            )
        key = uuid5(NAMESPACE_URL, f'idl-retired-reservation-release:{row["pk"]}')
        if Movement.objects.using(alias).filter(idempotency_key=key).exists():
            raise RuntimeError(
                f'Cannot retire reservation {row["pk"]}: the deterministic release key is already used.'
            )
        release_rows.append((row, product_id, key))

    # All source rows, hold movements, product rows and quantities are checked
    # before the first data mutation. The migration is atomic on supported DBs.
    for product_id, reserved_units in product_totals.items():
        Product.objects.using(alias).filter(pk=product_id).update(
            reserved_quantity=F('reserved_quantity') - reserved_units,
        )
    for row, product_id, key in release_rows:
        Movement.objects.using(alias).create(
            product_id=product_id,
            order_item_id=row['order_item_id'],
            reservation_id=row['pk'],
            movement_type='reservation_release',
            quantity=row['quantity'],
            physical_delta=0,
            reserved_delta=-row['quantity'],
            quarantined_delta=0,
            non_saleable_delta=0,
            reason_code='reservation_mechanism_retired',
            reason='Legacy online reservation released because timed reservations are retired.',
            idempotency_key=key,
            created_at=now,
        )
        Reservation.objects.using(alias).filter(pk=row['pk'], status='active').update(
            status='released', resolved_at=now, updated_at=now,
        )


def refuse_reverse(apps, schema_editor):
    raise IrreversibleError(
        'Legacy online reservations were released and cannot be reactivated safely.'
    )


class Migration(migrations.Migration):
    dependencies = [
        ('inventory', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(release_legacy_reservations, reverse_code=refuse_reverse),
    ]
