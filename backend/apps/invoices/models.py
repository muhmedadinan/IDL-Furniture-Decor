from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class InvoiceSequence(models.Model):
    """Singleton sequential counter locked during invoice issuance."""

    SINGLETON_PK = 1

    id = models.PositiveSmallIntegerField(
        primary_key=True,
        default=SINGLETON_PK,
        editable=False,
    )
    next_number = models.PositiveBigIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'invoices_invoicesequence'
        constraints = [
            models.CheckConstraint(
                condition=Q(id=1),
                name='invoices_sequence_one',
            ),
            models.CheckConstraint(
                condition=Q(next_number__gte=1),
                name='invoices_sequence_positive',
            ),
        ]


class OrderInvoiceQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('Issued invoices are immutable historical records.')

    def delete(self):
        raise ValidationError('Issued invoices are immutable historical records and cannot be deleted.')

    def bulk_create(self, objs, **kwargs):
        raise ValidationError('Invoices must be issued individually with sequence locking.')


class OrderInvoice(models.Model):
    """Immutable GST invoice snapshot issued once for an eligible Order."""

    order = models.OneToOneField(
        'orders.Order',
        on_delete=models.PROTECT,
        related_name='invoice',
    )
    invoice_number = models.CharField(max_length=64, unique=True, editable=False)
    sequence_number = models.PositiveBigIntegerField(unique=True, editable=False)
    issued_at = models.DateTimeField(default=timezone.now, editable=False)
    seller_snapshot = models.JSONField(editable=False)
    customer_snapshot = models.JSONField(editable=False)
    order_snapshot = models.JSONField(editable=False)
    items_snapshot = models.JSONField(editable=False)
    pricing_snapshot = models.JSONField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrderInvoiceQuerySet.as_manager()

    class Meta:
        db_table = 'invoices_orderinvoice'
        ordering = ('-issued_at', '-id')
        indexes = [
            models.Index(fields=('issued_at',), name='invoices_ord_inv_issued_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(invoice_number=''),
                name='invoices_number_nonempty',
            ),
            models.CheckConstraint(
                condition=Q(sequence_number__gte=1),
                name='invoices_seq_positive',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Issued invoices are immutable and cannot be modified.')
        return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ValidationError('Issued invoices are immutable and cannot be deleted.')

    def __str__(self):
        return f'Invoice {self.invoice_number} (Order #{self.order_id})'
