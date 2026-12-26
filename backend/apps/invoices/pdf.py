from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from django.utils.dateparse import parse_datetime
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    Image as RLImage,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.settings.models import StoreConfiguration

from .services import allocate_item_tax_breakdown


MAX_STORED_LOGO_BYTES = 2 * 1024 * 1024


INVOICE_TZ = ZoneInfo('Asia/Kolkata')

PAYMENT_METHOD_LABELS = {
    'razorpay': 'Razorpay',
    'cod': 'Cash on Delivery',
    'wallet': 'Wallet',
}

ORDER_STATUS_LABELS = {
    'pending_payment': 'Pending Payment',
    'confirmed': 'Confirmed',
    'processing': 'Processing',
    'shipped': 'Shipped',
    'out_for_delivery': 'Out for Delivery',
    'delivered': 'Delivered',
    'cancelled': 'Cancelled',
    'expired': 'Expired',
}

PAYMENT_STATUS_LABELS = {
    'pending': 'Pending',
    'authorized': 'Authorized',
    'paid': 'Paid',
    'failed': 'Failed',
    'refund_pending': 'Refund Pending',
    'partially_refunded': 'Partially Refunded',
    'refunded': 'Refunded',
}


def _money_str(value):
    try:
        return f'Rs. {Decimal(str(value or "0.00")):,.2f}'
    except Exception:
        return 'Rs. 0.00'


def _date_str(iso_value):
    dt = parse_datetime(iso_value or '')
    if dt is None:
        return '-'
    return dt.astimezone(INVOICE_TZ).strftime('%d %b %Y, %I:%M %p IST')


def _esc(value):
    return escape(str(value or ''))


def _format_address(addr):
    if not isinstance(addr, dict):
        return ''
    parts = [
        _esc(addr.get('address_line_1', '')),
        _esc(addr.get('address_line_2', '')),
        _esc(', '.join(filter(None, [addr.get('city', ''), addr.get('state', '')])) + (
            f" {addr.get('postal_code', '')}" if addr.get('postal_code') else ''
        )),
        _esc(addr.get('country', '')),
    ]
    return '<br/>'.join(p for p in parts if p and p.strip())


def _is_safe_storage_name(name):
    if not name or not isinstance(name, str):
        return False
    if name.startswith(('/', '\\')) or '\\' in name:
        return False
    parts = name.split('/')
    return all(part and part not in {'.', '..'} for part in parts)


def _load_logo_flowable(seller):
    """Load the invoice logo strictly from configured Django storage.

    Never performs arbitrary HTTP/HTTPS network fetches so PDF rendering cannot
    stall on external hosts or introduce SSRF risk.
    """
    logo_name = (seller or {}).get('store_logo_name') or ''
    if not _is_safe_storage_name(logo_name):
        return None

    logo_bytes = None
    storage = StoreConfiguration._meta.get_field('store_logo').storage
    try:
        with storage.open(logo_name, 'rb') as fh:
            data = fh.read(MAX_STORED_LOGO_BYTES + 1)
        if data and len(data) <= MAX_STORED_LOGO_BYTES:
            logo_bytes = data
    except Exception:
        logo_bytes = None

    if not logo_bytes:
        return None

    try:
        img = RLImage(BytesIO(logo_bytes))
        max_w, max_h = 34 * mm, 16 * mm
        scale = min(max_w / float(img.imageWidth), max_h / float(img.imageHeight), 1.0)
        img.drawWidth = float(img.imageWidth) * scale
        img.drawHeight = float(img.imageHeight) * scale
        img.hAlign = 'LEFT'
        return img
    except Exception:
        return None


class _NumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.setFont('Helvetica', 8)
            self.setFillColor(colors.HexColor('#666666'))
            self.drawString(16 * mm, 10 * mm, 'Computer-generated GST Tax Invoice')
            self.drawRightString(
                A4[0] - 16 * mm,
                10 * mm,
                f'Page {self._pageNumber} of {total_pages}',
            )
            super().showPage()
        super().save()


def render_invoice_pdf(payload):
    """Render an A4 multi-page tax invoice PDF from a serialized invoice payload."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {payload['invoice_number']}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'InvoiceTitle', parent=styles['Heading1'], fontName='Helvetica-Bold',
        fontSize=16, leading=20, textColor=colors.HexColor('#111111'), spaceAfter=2,
    )
    muted_style = ParagraphStyle(
        'InvoiceMuted', parent=styles['Normal'], fontName='Helvetica',
        fontSize=8.5, leading=12, textColor=colors.HexColor('#444444'),
    )
    label_style = ParagraphStyle(
        'InvoiceLabel', parent=styles['Normal'], fontName='Helvetica-Bold',
        fontSize=8, leading=11, textColor=colors.HexColor('#555555'),
    )
    body_style = ParagraphStyle(
        'InvoiceBody', parent=styles['Normal'], fontName='Helvetica',
        fontSize=8.5, leading=12, textColor=colors.HexColor('#111111'),
    )
    body_right = ParagraphStyle(
        'InvoiceBodyRight', parent=body_style, alignment=2,
    )
    header_cell = ParagraphStyle(
        'InvoiceHeaderCell', parent=styles['Normal'], fontName='Helvetica-Bold',
        fontSize=8, leading=10, textColor=colors.white,
    )
    header_cell_right = ParagraphStyle(
        'InvoiceHeaderCellRight', parent=header_cell, alignment=2,
    )

    seller = payload['seller']
    customer = payload['customer']
    order_info = payload['order']
    items = payload['items']
    pricing = payload['pricing']
    live = payload['live_status']

    story = []

    # Header: Logo + Store Info | TAX INVOICE metadata
    logo = _load_logo_flowable(seller)
    left_parts = []
    if logo is not None:
        left_parts.append(logo)
        left_parts.append(Spacer(1, 3 * mm))
    seller_lines = [f"<b>{_esc(seller.get('store_name', ''))}</b>", _format_address(seller)]
    if seller.get('phone'):
        seller_lines.append(f"Phone: {_esc(seller['phone'])}")
    if seller.get('email'):
        seller_lines.append(f"Email: {_esc(seller['email'])}")
    if seller.get('gstin'):
        seller_lines.append(f"<b>GSTIN:</b> {_esc(seller['gstin'])}")
    left_parts.append(Paragraph('<br/>'.join(filter(None, seller_lines)), muted_style))

    order_ref = order_info.get('order_number') or f"#{order_info.get('order_id')}"
    right_text = '<br/>'.join([
        f"<b>Invoice No:</b> {_esc(payload['invoice_number'])}",
        f"<b>Invoice Date:</b> {_date_str(payload['issued_at'])}",
        f"<b>Order ID:</b> {_esc(order_ref)}",
        f"<b>Order Date:</b> {_date_str(order_info.get('order_date'))}",
        f"<b>Payment Method:</b> {_esc(PAYMENT_METHOD_LABELS.get(live['payment_method'], live['payment_method']))}",
        f"<b>Payment Status:</b> {_esc(PAYMENT_STATUS_LABELS.get(live['payment_status'], live['payment_status']))}",
        f"<b>Order Status:</b> {_esc(ORDER_STATUS_LABELS.get(live['order_status'], live['order_status']))}",
    ])

    header_table = Table(
        [[left_parts, [Paragraph('TAX INVOICE', title_style), Paragraph(right_text, body_style)]]],
        colWidths=[96 * mm, 82 * mm],
    )
    header_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ('LINEBELOW', (0, 0), (-1, 0), 1, colors.HexColor('#111111')),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 5 * mm))

    # Customer billing & shipping address block
    billing = customer.get('billing_address') or {}
    shipping = customer.get('shipping_address') or billing
    billing_lines = [f"<b>{_esc(customer.get('name', ''))}</b>", _format_address(billing)]
    if customer.get('phone'):
        billing_lines.append(f"Phone: {_esc(customer['phone'])}")
    if customer.get('email'):
        billing_lines.append(f"Email: {_esc(customer['email'])}")

    shipping_title = 'SHIPPING ADDRESS'
    shipping_content = (
        Paragraph('Same as billing address', muted_style)
        if customer.get('billing_same_as_shipping')
        else Paragraph('<br/>'.join(filter(None, [
            f"<b>{_esc(shipping.get('full_name', ''))}</b>",
            _format_address(shipping),
            f"Phone: {_esc(shipping['phone'])}" if shipping.get('phone') else '',
        ])), body_style)
    )

    addr_table = Table(
        [[
            [Paragraph('BILLING ADDRESS', label_style), Spacer(1, 1.5 * mm), Paragraph('<br/>'.join(filter(None, billing_lines)), body_style)],
            [Paragraph(shipping_title, label_style), Spacer(1, 1.5 * mm), shipping_content],
        ]],
        colWidths=[96 * mm, 82 * mm],
    )
    addr_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
        ('LINEBEFORE', (1, 0), (1, -1), 0.5, colors.HexColor('#CCCCCC')),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 7),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
    ]))
    story.append(addr_table)
    story.append(Spacer(1, 5 * mm))

    # Items table (repeatRows=1 for automatic multi-page repeating headers)
    col_widths = [54 * mm, 12 * mm, 24 * mm, 22 * mm, 22 * mm, 20 * mm, 24 * mm]
    table_rows = [[
        Paragraph('Product / SKU', header_cell),
        Paragraph('Qty', header_cell_right),
        Paragraph('Orig. Price', header_cell_right),
        Paragraph('Offer Disc.', header_cell_right),
        Paragraph('Coupon Disc.', header_cell_right),
        Paragraph('Taxable*', header_cell_right),
        Paragraph('Final Total', header_cell_right),
    ]]

    reconciled_items = (
        items
        if items and all('taxable_value' in row for row in items)
        else allocate_item_tax_breakdown(items_snapshot=items, pricing_snapshot=pricing)
    )

    for item in reconciled_items:
        product_disc = Decimal(str(item.get('product_discount_inclusive', '0.00')))
        offer_disc = Decimal(str(item.get('offer_discount_inclusive', '0.00')))
        combined_offer_disc = product_disc + offer_disc
        coupon_share = Decimal(str(item.get('coupon_discount_share_inclusive', '0.00')))
        final_total = Decimal(str(item.get('final_item_total_inclusive', '0.00')))
        item_taxable = Decimal(str(item.get('taxable_value', '0.00')))

        label = f"<b>{_esc(item.get('product_name', ''))}</b>"
        if item.get('sku'):
            label += f"<br/><font size='7.5' color='#555555'>SKU: {_esc(item['sku'])}</font>"
        if item.get('offer_name'):
            label += f"<br/><font size='7' color='#555555'>Offer: {_esc(item['offer_name'])}</font>"

        table_rows.append([
            Paragraph(label, body_style),
            Paragraph(str(item.get('quantity', 0)), body_right),
            Paragraph(_money_str(item.get('original_unit_price_inclusive')), body_right),
            Paragraph(f"-{_money_str(combined_offer_disc)}" if combined_offer_disc > 0 else _money_str(0), body_right),
            Paragraph(f"-{_money_str(coupon_share)}" if coupon_share > 0 else _money_str(0), body_right),
            Paragraph(_money_str(item_taxable), body_right),
            Paragraph(_money_str(final_total), body_right),
        ])

    items_table = Table(table_rows, colWidths=col_widths, repeatRows=1)
    items_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#111111')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#DDDDDD')),
        ('LINEBELOW', (0, 0), (-1, 0), 1, colors.HexColor('#111111')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#FAFAFA')]),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(items_table)
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph('*All product prices are GST-inclusive (18%). Shipping carries no GST.', muted_style))
    story.append(Spacer(1, 5 * mm))

    # Tax Breakdown & Totals summary (kept together across page breaks)
    tax_rows = [
        [Paragraph('<b>GST BREAKDOWN</b>', label_style), Paragraph('<b>Amount</b>', ParagraphStyle('R', parent=label_style, alignment=2))],
        ['Taxable Product Value', _money_str(pricing['taxable_value'])],
    ]
    if pricing['tax_type'] == 'intra_state':
        tax_rows.append([f"CGST ({pricing['cgst_rate']}%)", _money_str(pricing['cgst_amount'])])
        tax_rows.append([f"SGST ({pricing['sgst_rate']}%)", _money_str(pricing['sgst_amount'])])
    else:
        tax_rows.append([f"IGST ({pricing['igst_rate']}%)", _money_str(pricing['igst_amount'])])
    tax_rows.append(['Total GST (included in product total)', _money_str(pricing['total_gst_amount'])])
    tax_rows.append(['GST on Shipping', _money_str(pricing.get('shipping_gst_amount', '0.00'))])

    tax_table = Table(tax_rows, colWidths=[56 * mm, 28 * mm])
    tax_table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#DDDDDD')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#F2F2F2')),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 8),
        ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))

    summary_rows = [
        ['Product Subtotal (Original)', _money_str(pricing['original_items_subtotal_inclusive'])],
    ]
    if Decimal(str(pricing.get('product_discount_inclusive', '0.00'))) > 0:
        summary_rows.append(['Product Discount', f"-{_money_str(pricing['product_discount_inclusive'])}"])
    if Decimal(str(pricing.get('offer_discount_inclusive', '0.00'))) > 0:
        summary_rows.append(['Offer Discount', f"-{_money_str(pricing['offer_discount_inclusive'])}"])
    if Decimal(str(pricing.get('coupon_discount_inclusive', '0.00'))) > 0:
        label = 'Coupon Discount'
        if pricing.get('coupon_code'):
            label += f" ({pricing['coupon_code']})"
        summary_rows.append([label, f"-{_money_str(pricing['coupon_discount_inclusive'])}"])
    summary_rows.append(['Shipping Charge (No GST)', _money_str(pricing['shipping_amount_inclusive'])])
    summary_rows.append(['Final Order Amount', _money_str(pricing['final_order_amount_inclusive'])])
    if Decimal(str(pricing.get('wallet_amount_inclusive', '0.00'))) > 0:
        summary_rows.append(['Wallet Contribution', f"-{_money_str(pricing['wallet_amount_inclusive'])}"])
    summary_rows.append(['Final Payable Amount', _money_str(pricing['payable_total_inclusive'])])
    summary_rows.append(['Amount Paid (Verified)', _money_str(live['amount_paid'])])
    summary_rows.append(['Amount Outstanding', _money_str(live['amount_outstanding'])])

    summary_table = Table(summary_rows, colWidths=[56 * mm, 32 * mm])
    summary_table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#DDDDDD')),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.2),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('FONTNAME', (0, -3), (-1, -3), 'Helvetica-Bold'),
        ('BACKGROUND', (0, -3), (-1, -3), colors.HexColor('#F2F2F2')),
        ('LINEABOVE', (0, -3), (-1, -3), 1, colors.HexColor('#111111')),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))

    bottom_block = Table(
        [[tax_table, summary_table]],
        colWidths=[88 * mm, 90 * mm],
    )
    bottom_block.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))

    footer_notes = [bottom_block]
    refund_summary = live.get('refund_summary')
    if refund_summary:
        footer_notes.append(Spacer(1, 4 * mm))
        if refund_summary.get('source') == 'return_request':
            rr_status = refund_summary.get('status')
            total_amt = Decimal(str(refund_summary.get('amount', '0.00')))
            prod_amt = refund_summary.get('product_refund_amount', '0.00')
            ship_amt = refund_summary.get('shipping_refund_amount', '0.00')
            if rr_status == 'pending_review':
                header = '<b>Separate Return Record:</b> Pending Admin Review'
                detail = ''
            elif rr_status == 'rejected':
                header = '<b>Separate Return Record:</b> Rejected (No Refund Issued)'
                detail = ''
            elif total_amt <= Decimal('0.00'):
                header = '<b>Separate Return Record:</b> Approved - No Refund Due'
                detail = f" | Total {_money_str(total_amt)}"
            elif refund_summary.get('wallet_credited'):
                header = '<b>Separate Return Record:</b> Approved &amp; Credited to Internal Wallet'
                detail = (
                    f" | Total {_money_str(total_amt)} "
                    f"(Product {_money_str(prod_amt)}, Shipping {_money_str(ship_amt)})"
                )
            else:
                header = '<b>Separate Return Record:</b> Approved (Wallet Credit Pending)'
                detail = (
                    f" | Total {_money_str(total_amt)} "
                    f"(Product {_money_str(prod_amt)}, Shipping {_money_str(ship_amt)})"
                )
            footer_notes.append(Paragraph(
                f"{header}{detail}. {_esc(refund_summary.get('note', ''))}",
                muted_style,
            ))
        else:
            footer_notes.append(Paragraph(
                f"<b>Separate Refund Record:</b> Status {_esc(refund_summary['status'].replace('_', ' ').title())} "
                f"| Amount {_money_str(refund_summary['amount'])}. "
                f"{_esc(refund_summary.get('note', ''))}",
                muted_style,
            ))

    if live.get('order_status') == 'cancelled':
        footer_notes.append(Spacer(1, 2 * mm))
        footer_notes.append(Paragraph(
            '<b>Note:</b> This order is currently cancelled. The original tax invoice remains preserved as a historical record.',
            muted_style,
        ))

    story.append(KeepTogether(footer_notes))

    doc.build(story, canvasmaker=_NumberedCanvas)
    return buffer.getvalue()
