from decimal import Decimal, ROUND_HALF_EVEN
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.orders.models import Order
from apps.settings.models import StoreConfiguration
from common.indian_states import get_gst_state_code, normalize_state_name

from .models import InvoiceSequence, OrderInvoice


CENT = Decimal('0.01')
ZERO = Decimal('0.00')
GST_RATE = Decimal('18.00')
HALF_GST_RATE = Decimal('9.00')
GST_DIVISOR = Decimal('1.18')
INVOICE_TZ = ZoneInfo('Asia/Kolkata')

ELIGIBLE_INVOICE_ORDER_STATUSES = {
    Order.Status.CONFIRMED,
    Order.Status.PROCESSING,
    Order.Status.SHIPPED,
    Order.Status.OUT_FOR_DELIVERY,
    Order.Status.DELIVERED,
    Order.Status.CANCELLED,
}


class InvoiceError(Exception):
    """Base error for invoice retrieval/issuance."""


class InvoiceNotEligibleError(InvoiceError):
    """Raised when an order is not eligible for a GST tax invoice."""


class InvoiceConfigurationIncompleteError(InvoiceError):
    """Raised when required seller legal details are missing from StoreConfiguration."""

    def __init__(self, missing_fields):
        self.missing_fields = list(missing_fields)
        readable = ', '.join(field.replace('_', ' ') for field in self.missing_fields)
        super().__init__(
            f'Store tax details are incomplete. Admin must configure: {readable}.'
        )


class InvoiceIssuanceConflictError(InvoiceError):
    """Raised when invoice issuance hits a non-duplicate database integrity conflict."""


def _money(value):
    return Decimal(str(value or '0.00')).quantize(CENT, rounding=ROUND_HALF_EVEN)


def _fmt(value):
    return format(_money(value), '.2f')


def _normalize_state(value):
    return normalize_state_name(value)


def _allocate_coupon_shares(items, coupon_discount):
    """Proportionally allocate coupon discount across order items for invoice display.

    Uses stored line totals only; the final line absorbs rounding remainder so
    allocated shares always sum exactly to ``coupon_discount``.
    """
    coupon_discount = _money(coupon_discount)
    if coupon_discount <= ZERO or not items:
        return [ZERO for _ in items]

    subtotal = sum((_money(item.line_total_inclusive) for item in items), ZERO)
    if subtotal <= ZERO:
        return [ZERO for _ in items]

    shares = []
    allocated = ZERO
    for index, item in enumerate(items):
        if index == len(items) - 1:
            share = max(coupon_discount - allocated, ZERO).quantize(CENT, rounding=ROUND_HALF_EVEN)
        else:
            line_total = _money(item.line_total_inclusive)
            share = (coupon_discount * line_total / subtotal).quantize(CENT, rounding=ROUND_HALF_EVEN)
            allocated += share
        shares.append(share)
    return shares


def allocate_item_tax_breakdown(*, items_snapshot, pricing_snapshot):
    """Reconcile per-item GST fields against the authoritative order-level totals.

    Distributes ``pricing_snapshot['taxable_value']`` proportionally across items
    with ``final_item_total_inclusive > 0`` using ``ROUND_HALF_EVEN``. The last
    positive-total item absorbs any rounding remainder so zero-total lines stay
    at ``0.00``, no value is ever negative, per-item taxable value / CGST / SGST
    / IGST / total GST sum exactly to the authoritative invoice totals, and every
    row satisfies ``taxable_value + total_gst_amount == final_item_total``.
    """
    if not items_snapshot:
        return items_snapshot

    net_gross = _money(pricing_snapshot.get('net_product_amount_inclusive'))
    auth_taxable = _money(pricing_snapshot.get('taxable_value'))
    auth_cgst = _money(pricing_snapshot.get('cgst_amount'))
    auth_igst = _money(pricing_snapshot.get('igst_amount'))
    tax_type = pricing_snapshot.get('tax_type')

    gross_values = [_money(item.get('final_item_total_inclusive')) for item in items_snapshot]
    nonzero_indices = [idx for idx, gross in enumerate(gross_values) if gross > ZERO]
    remainder_idx = nonzero_indices[-1] if nonzero_indices else None

    taxable_allocated = ZERO
    cgst_allocated = ZERO
    igst_allocated = ZERO
    result = []

    for index, (item, item_gross) in enumerate(zip(items_snapshot, gross_values)):
        row = dict(item)

        if net_gross <= ZERO or remainder_idx is None or item_gross <= ZERO:
            row['taxable_value'] = _fmt(ZERO)
            row['cgst_amount'] = _fmt(ZERO)
            row['sgst_amount'] = _fmt(ZERO)
            row['igst_amount'] = _fmt(ZERO)
            row['total_gst_amount'] = _fmt(ZERO)
            result.append(row)
            continue

        if index == remainder_idx:
            item_taxable = (auth_taxable - taxable_allocated).quantize(
                CENT, rounding=ROUND_HALF_EVEN,
            )
        else:
            item_taxable = (auth_taxable * item_gross / net_gross).quantize(
                CENT, rounding=ROUND_HALF_EVEN,
            )
        item_taxable = min(max(item_taxable, ZERO), item_gross)
        item_total_gst = (item_gross - item_taxable).quantize(CENT, rounding=ROUND_HALF_EVEN)
        taxable_allocated += item_taxable

        if tax_type == 'intra_state':
            if index == remainder_idx:
                item_cgst = (auth_cgst - cgst_allocated).quantize(
                    CENT, rounding=ROUND_HALF_EVEN,
                )
            else:
                item_cgst = (item_total_gst / Decimal('2')).quantize(
                    CENT, rounding=ROUND_HALF_EVEN,
                )
            item_cgst = min(max(item_cgst, ZERO), item_total_gst)
            item_sgst = (item_total_gst - item_cgst).quantize(CENT, rounding=ROUND_HALF_EVEN)
            item_igst = ZERO
            cgst_allocated += item_cgst
        else:
            item_cgst = ZERO
            item_sgst = ZERO
            if index == remainder_idx:
                item_igst = (auth_igst - igst_allocated).quantize(
                    CENT, rounding=ROUND_HALF_EVEN,
                )
            else:
                item_igst = item_total_gst
            item_igst = min(max(item_igst, ZERO), item_total_gst)
            igst_allocated += item_igst

        row['taxable_value'] = _fmt(item_taxable)
        row['cgst_amount'] = _fmt(item_cgst)
        row['sgst_amount'] = _fmt(item_sgst)
        row['igst_amount'] = _fmt(item_igst)
        row['total_gst_amount'] = _fmt(item_total_gst)
        result.append(row)

    return result


def _build_snapshots(*, order, store_config, request=None):
    items = list(order.items.select_related('product').order_by('id'))
    coupon_discount = _money(order.coupon_discount_inclusive)
    coupon_shares = _allocate_coupon_shares(items, coupon_discount)

    original_subtotal = ZERO
    total_offer_discount = ZERO
    items_snapshot = []
    for item, coupon_share in zip(items, coupon_shares):
        qty = int(item.quantity)
        orig_unit = _money(item.original_unit_price_inclusive)
        orig_line = (orig_unit * qty).quantize(CENT, rounding=ROUND_HALF_EVEN)
        unit_price = _money(item.unit_price_inclusive)
        line_total = _money(item.line_total_inclusive)
        offer_discount = _money(getattr(item, 'offer_discount_inclusive_snapshot', ZERO))
        product_discount = max(orig_line - line_total - offer_discount, ZERO).quantize(
            CENT, rounding=ROUND_HALF_EVEN,
        )
        final_item_total = max(line_total - coupon_share, ZERO).quantize(
            CENT, rounding=ROUND_HALF_EVEN,
        )
        original_subtotal += orig_line
        total_offer_discount += offer_discount

        sku = ''
        product = getattr(item, 'product', None)
        if product is not None:
            sku = getattr(product, 'sku', '') or f'PRD-{product.pk}'
        else:
            sku = f'PRD-{item.product_id}'

        items_snapshot.append({
            'product_id': item.product_id,
            'sku': sku,
            'product_name': item.product_name_snapshot,
            'quantity': qty,
            'original_unit_price_inclusive': _fmt(orig_unit),
            'original_line_total_inclusive': _fmt(orig_line),
            'discount_percentage_snapshot': _fmt(item.discount_percentage_snapshot),
            'product_discount_inclusive': _fmt(product_discount),
            'offer_id': getattr(item, 'offer_id_snapshot', None),
            'offer_name': getattr(item, 'offer_name_snapshot', '') or '',
            'offer_discount_inclusive': _fmt(offer_discount),
            'unit_price_inclusive': _fmt(unit_price),
            'line_total_inclusive': _fmt(line_total),
            'coupon_discount_share_inclusive': _fmt(coupon_share),
            'final_item_total_inclusive': _fmt(final_item_total),
        })

    items_subtotal = _money(order.items_subtotal_inclusive)
    shipping_amount = _money(order.shipping_amount_inclusive)
    wallet_amount = _money(order.wallet_amount_inclusive)
    payable_total = _money(order.payable_total_inclusive)
    total_product_discount = max(original_subtotal - items_subtotal - total_offer_discount, ZERO).quantize(
        CENT, rounding=ROUND_HALF_EVEN,
    )
    final_order_amount = max(
        items_subtotal + shipping_amount - coupon_discount,
        ZERO,
    ).quantize(CENT, rounding=ROUND_HALF_EVEN)

    # GST-inclusive 18% split on discounted product subtotal after coupon discount.
    # Shipping strictly follows the no-GST rule.
    net_product_taxable_gross = max(items_subtotal - coupon_discount, ZERO).quantize(
        CENT, rounding=ROUND_HALF_EVEN,
    )
    taxable_value = (net_product_taxable_gross / GST_DIVISOR).quantize(
        CENT, rounding=ROUND_HALF_EVEN,
    )
    total_gst = (net_product_taxable_gross - taxable_value).quantize(
        CENT, rounding=ROUND_HALF_EVEN,
    )

    seller_state_code = get_gst_state_code(store_config.state)
    buyer_state_code = get_gst_state_code(order.delivery_state_snapshot)
    if seller_state_code and buyer_state_code:
        is_intra_state = seller_state_code == buyer_state_code
    else:
        is_intra_state = (
            _normalize_state(store_config.state) == _normalize_state(order.delivery_state_snapshot)
        )
    if is_intra_state:
        tax_type = 'intra_state'
        cgst_rate = HALF_GST_RATE
        sgst_rate = HALF_GST_RATE
        igst_rate = ZERO
        cgst_amount = (total_gst / Decimal('2')).quantize(CENT, rounding=ROUND_HALF_EVEN)
        sgst_amount = (total_gst - cgst_amount).quantize(CENT, rounding=ROUND_HALF_EVEN)
        igst_amount = ZERO
    else:
        tax_type = 'inter_state'
        cgst_rate = ZERO
        sgst_rate = ZERO
        igst_rate = GST_RATE
        cgst_amount = ZERO
        sgst_amount = ZERO
        igst_amount = total_gst

    address_snapshot = {
        'full_name': order.customer_name_snapshot,
        'phone': order.customer_mobile_snapshot,
        'address_line_1': order.delivery_address_line_1_snapshot,
        'address_line_2': order.delivery_address_line_2_snapshot,
        'city': order.delivery_city_snapshot,
        'state': order.delivery_state_snapshot,
        'postal_code': order.delivery_postal_code_snapshot,
        'country': order.delivery_country_snapshot,
    }

    customer_snapshot = {
        'name': order.customer_name_snapshot,
        'phone': order.customer_mobile_snapshot,
        'email': getattr(order.customer, 'email', '') or '',
        'billing_address': address_snapshot,
        'shipping_address': address_snapshot,
        'billing_same_as_shipping': True,
    }

    order_snapshot = {
        'order_id': order.pk,
        'order_number': str(order.order_number),
        'order_date': order.created_at.isoformat(),
        'currency': order.currency,
        'payment_method': order.payment_method,
        'coupon_code': order.coupon_code_snapshot or '',
    }

    pricing_snapshot = {
        'original_items_subtotal_inclusive': _fmt(original_subtotal),
        'product_discount_inclusive': _fmt(total_product_discount),
        'offer_discount_inclusive': _fmt(total_offer_discount),
        'items_subtotal_inclusive': _fmt(items_subtotal),
        'coupon_code': order.coupon_code_snapshot or '',
        'coupon_discount_inclusive': _fmt(coupon_discount),
        'net_product_amount_inclusive': _fmt(net_product_taxable_gross),
        'shipping_amount_inclusive': _fmt(shipping_amount),
        'shipping_gst_amount': _fmt(ZERO),
        'final_order_amount_inclusive': _fmt(final_order_amount),
        'wallet_amount_inclusive': _fmt(wallet_amount),
        'payable_total_inclusive': _fmt(payable_total),
        'tax_type': tax_type,
        'gst_rate_percentage': _fmt(GST_RATE),
        'taxable_value': _fmt(taxable_value),
        'cgst_rate': _fmt(cgst_rate),
        'cgst_amount': _fmt(cgst_amount),
        'sgst_rate': _fmt(sgst_rate),
        'sgst_amount': _fmt(sgst_amount),
        'igst_rate': _fmt(igst_rate),
        'igst_amount': _fmt(igst_amount),
        'total_gst_amount': _fmt(total_gst),
    }
    items_snapshot = allocate_item_tax_breakdown(
        items_snapshot=items_snapshot,
        pricing_snapshot=pricing_snapshot,
    )

    return {
        'seller_snapshot': store_config.build_seller_snapshot(request=request),
        'customer_snapshot': customer_snapshot,
        'order_snapshot': order_snapshot,
        'items_snapshot': items_snapshot,
        'pricing_snapshot': pricing_snapshot,
    }


def _format_invoice_number(prefix, sequence_number, issued_at):
    year = timezone.localtime(issued_at, INVOICE_TZ).year
    clean_prefix = (prefix or 'INV').strip().upper().rstrip('-')
    return f'{clean_prefix}-{year}-{sequence_number:06d}'


def get_or_issue_invoice_for_customer(*, order_id, customer, request=None):
    """Return the immutable ``OrderInvoice`` for ``customer``'s order, issuing once if needed.

    Returns ``None`` when the order does not exist or does not belong to ``customer``.
    Raises ``InvoiceNotEligibleError`` for unconfirmed/expired orders and
    ``InvoiceConfigurationIncompleteError`` when required seller tax fields are missing.
    """
    order = Order.objects.filter(pk=order_id, customer=customer).first()
    if order is None:
        return None

    existing = OrderInvoice.objects.select_related('order').filter(order=order).first()
    if existing is not None:
        return existing

    if order.status not in ELIGIBLE_INVOICE_ORDER_STATUSES:
        raise InvoiceNotEligibleError(
            'An invoice is available once the order is confirmed.'
        )

    store_config = StoreConfiguration.objects.filter(pk=StoreConfiguration.SINGLETON_PK).first()
    if store_config is None:
        raise InvoiceConfigurationIncompleteError(StoreConfiguration().missing_invoice_fields())
    missing = store_config.missing_invoice_fields()
    if missing:
        raise InvoiceConfigurationIncompleteError(missing)

    try:
        with transaction.atomic():
            locked_order = (
                Order.objects.select_for_update()
                .select_related('customer')
                .filter(pk=order.pk, customer=customer)
                .first()
            )
            if locked_order is None:
                return None

            existing = OrderInvoice.objects.select_related('order').filter(order=locked_order).first()
            if existing is not None:
                return existing

            if locked_order.status not in ELIGIBLE_INVOICE_ORDER_STATUSES:
                raise InvoiceNotEligibleError(
                    'An invoice is available once the order is confirmed.'
                )

            locked_config = StoreConfiguration.objects.select_for_update().filter(
                pk=StoreConfiguration.SINGLETON_PK,
            ).first()
            if locked_config is None:
                raise InvoiceConfigurationIncompleteError(StoreConfiguration().missing_invoice_fields())
            missing = locked_config.missing_invoice_fields()
            if missing:
                raise InvoiceConfigurationIncompleteError(missing)

            sequence, _ = InvoiceSequence.objects.select_for_update().get_or_create(
                pk=InvoiceSequence.SINGLETON_PK,
                defaults={'next_number': 1},
            )
            seq_number = sequence.next_number
            issued_at = timezone.now()
            invoice_number = _format_invoice_number(
                locked_config.invoice_prefix, seq_number, issued_at,
            )
            snapshots = _build_snapshots(
                order=locked_order,
                store_config=locked_config,
                request=request,
            )
            invoice = OrderInvoice.objects.create(
                order=locked_order,
                invoice_number=invoice_number,
                sequence_number=seq_number,
                issued_at=issued_at,
                **snapshots,
            )
            sequence.next_number = seq_number + 1
            sequence.save(update_fields=['next_number', 'updated_at'])
            return invoice
    except IntegrityError as exc:
        existing = OrderInvoice.objects.select_related('order').filter(
            order_id=order_id,
            order__customer=customer,
        ).first()
        if existing is not None:
            return existing
        raise InvoiceIssuanceConflictError(
            'Invoice issuance conflicted with a concurrent database operation. Please retry.'
        ) from exc


def _build_live_payment_and_refund_status(order):
    """Read current backend payment/order/refund status separately from the frozen invoice."""
    wallet_amount = _money(order.wallet_amount_inclusive)
    payable_total = _money(order.payable_total_inclusive)

    # Wallet contribution is counted exactly once.
    if order.payment_status in {
        Order.PaymentStatus.PAID,
        Order.PaymentStatus.REFUND_PENDING,
        Order.PaymentStatus.PARTIALLY_REFUNDED,
        Order.PaymentStatus.REFUNDED,
    }:
        amount_paid = (wallet_amount + payable_total).quantize(CENT, rounding=ROUND_HALF_EVEN)
        amount_outstanding = ZERO
    elif order.status == Order.Status.CANCELLED:
        # Cancelled unpaid/failed/authorized orders owe no remaining payable amount.
        amount_paid = wallet_amount
        amount_outstanding = ZERO
    else:
        amount_paid = wallet_amount
        amount_outstanding = payable_total

    refund_summary = None
    refund_request = getattr(order, 'customer_refund_request', None)
    return_request = getattr(order, 'return_request', None)
    if refund_request is not None:
        refund_summary = {
            'status': refund_request.status,
            'amount': _fmt(refund_request.amount),
            'requested_at': refund_request.requested_at.isoformat() if refund_request.requested_at else None,
            'decided_at': refund_request.decided_at.isoformat() if refund_request.decided_at else None,
            'note': 'Refunds and credit notes are tracked separately from the original tax invoice.',
        }
    elif return_request is not None:
        if return_request.status == 'pending_review':
            note = (
                'Return request is pending Admin review. Approved eligible refunds are '
                'credited to the internal Wallet separately from the original tax invoice.'
            )
        elif return_request.status == 'rejected':
            note = (
                'Return request was rejected; no Wallet refund was issued. '
                'The original tax invoice remains unchanged.'
            )
        elif _money(return_request.refund_amount) <= ZERO:
            note = (
                'Return request was approved with no Wallet refund due. '
                'The original tax invoice remains unchanged.'
            )
        else:
            note = (
                'Approved return refund is tracked separately from the original tax invoice '
                'and credited to the internal Wallet (no Razorpay provider refund).'
            )
        refund_summary = {
            'source': 'return_request',
            'status': return_request.status,
            'amount': _fmt(return_request.refund_amount),
            'product_refund_amount': _fmt(return_request.product_refund_amount),
            'shipping_refund_amount': _fmt(return_request.shipping_refund_amount),
            'wallet_credited': return_request.wallet_credited,
            'requested_at': return_request.requested_at.isoformat() if return_request.requested_at else None,
            'decided_at': return_request.decided_at.isoformat() if return_request.decided_at else None,
            'note': note,
        }

    return {
        'order_status': order.status,
        'payment_method': order.payment_method,
        'payment_status': order.payment_status,
        'payment_verified_at': order.payment_verified_at.isoformat() if order.payment_verified_at else None,
        'cod_collected_at': order.cod_collected_at.isoformat() if order.cod_collected_at else None,
        'amount_paid': _fmt(amount_paid),
        'amount_outstanding': _fmt(amount_outstanding),
        'refund_summary': refund_summary,
    }


def build_invoice_payload(invoice):
    order = (
        Order.objects.select_related('customer_refund_request', 'return_request')
        .get(pk=invoice.order_id)
    )
    return {
        'invoice_number': invoice.invoice_number,
        'issued_at': invoice.issued_at.isoformat(),
        'seller': invoice.seller_snapshot,
        'customer': invoice.customer_snapshot,
        'order': invoice.order_snapshot,
        'items': invoice.items_snapshot,
        'pricing': invoice.pricing_snapshot,
        'live_status': _build_live_payment_and_refund_status(order),
    }
