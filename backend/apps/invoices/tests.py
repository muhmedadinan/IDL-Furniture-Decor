import base64
import re
import zlib
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
from shutil import rmtree
from tempfile import mkdtemp
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APIClient

from apps.addresses.models import Address
from apps.auth.models import User
from apps.category.models import Category
from apps.invoices.models import InvoiceSequence, OrderInvoice
from apps.invoices.services import (
    InvoiceIssuanceConflictError,
    allocate_item_tax_breakdown,
    get_or_issue_invoice_for_customer,
)
from apps.orders.models import CommerceConfiguration, Order, OrderItem, OrderStatusHistory
from apps.orders.services import create_cod_order_with_items
from apps.payments.services import record_verified_online_payment
from apps.payments.tests.helpers import create_legacy_pending_order
from apps.products.models import Product
from apps.returns_refunds.models import CustomerRefundRequest
from apps.returns_refunds.return_services import (
    approve_return_request,
    create_return_request,
    reject_return_request,
)
from apps.settings.models import StoreConfiguration


VALID_GSTIN = '29ABCDE1234F1Z5'


def _make_logo_upload(name='store-logo.png', size=(80, 40)):
    buf = BytesIO()
    Image.new('RGB', size, color=(15, 15, 15)).save(buf, format='PNG')
    return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')


def _extract_pdf_text_and_page_count(pdf_bytes):
    """Lightweight ReportLab PDF inspection without extra dependencies.

    ReportLab encodes streams with ASCII85Decode + FlateDecode by default.
    """
    page_count = len(re.findall(rb'/Type\s*/Page\b', pdf_bytes))
    chunks = []
    for match in re.finditer(rb'stream\r?\n(.*?)\r?\n?endstream', pdf_bytes, re.DOTALL):
        raw = match.group(1)
        decoded = None
        stripped = raw.strip()
        try:
            a85_bytes = base64.a85decode(stripped, adobe=True)
        except ValueError:
            a85_bytes = None
        if a85_bytes is not None:
            try:
                decoded = zlib.decompress(a85_bytes)
            except zlib.error:
                decoded = a85_bytes
        if decoded is None:
            try:
                decoded = zlib.decompress(raw)
            except zlib.error:
                decoded = raw
        chunks.append(decoded)
    joined = b'\n'.join(chunks).decode('latin-1', errors='ignore')
    return joined, page_count


def _normalize_pdf_text(raw_text):
    """Extract literal PDF string tokens, unescape parens/backslashes, and collapse whitespace."""
    tokens = re.findall(r'\(((?:\\.|[^\\()])*)\)', raw_text)
    unescaped = [re.sub(r'\\([()\\])', r'\1', token) for token in tokens]
    return re.sub(r'\s+', ' ', ' '.join(unescaped)).strip()


def _temp_media_settings(media_root):
    return {
        'MEDIA_ROOT': media_root,
        'STORAGES': {
            'default': {
                'BACKEND': 'django.core.files.storage.FileSystemStorage',
            },
            'staticfiles': {
                'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
            },
        },
    }


def _configure_store(*, state='Karnataka', logo=None, **overrides):
    defaults = {
        'store_name': 'IDL Furniture & Decor',
        'address_line_1': '100 Feet Road',
        'address_line_2': 'Indiranagar',
        'city': 'Bengaluru',
        'state': state,
        'postal_code': '560038',
        'country': 'India',
        'phone': '9876543210',
        'email': 'billing@idlfurniture.example',
        'gstin': VALID_GSTIN,
        'invoice_prefix': 'IDL',
    }
    defaults.update(overrides)
    if logo is not None:
        defaults['store_logo'] = logo
    config, _ = StoreConfiguration.objects.update_or_create(
        pk=StoreConfiguration.SINGLETON_PK,
        defaults=defaults,
    )
    return config


class InvoiceDomainAndAPITests(TestCase):
    def setUp(self):
        self.media_root = mkdtemp(prefix='idl-invoices-test-')
        self.settings_override = override_settings(**_temp_media_settings(self.media_root))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.addCleanup(lambda: rmtree(self.media_root, ignore_errors=True))

        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        self.customer = User.objects.create_user(
            username='inv-customer',
            email='inv-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.other_customer = User.objects.create_user(
            username='inv-other',
            email='inv-other@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        self.admin = User.objects.create_user(
            username='inv-admin',
            email='inv-admin@example.com',
            password='SecurePassword123!',
            role='admin',
        )
        self.category = Category.objects.create(name='Living Room')
        self.client = APIClient()
        self.client.force_authenticate(self.customer)

    def _create_address(self, user, *, state='Karnataka', city='Bengaluru'):
        return Address.objects.create(
            user=user,
            full_name=f'{user.username} Buyer',
            phone_number='9876543210',
            address_line_1='12 Sample Street',
            city=city,
            state=state,
            postal_code='560001' if state == 'Karnataka' else '682001',
            country='India',
        )

    def _create_product(self, name, price, discount='0.00', stock=20):
        return Product.objects.create(
            name=name,
            price=Decimal(str(price)),
            discount_percentage=Decimal(str(discount)),
            category=self.category,
            stock_quantity=stock,
            maximum_quantity_per_customer=10,
            is_published=True,
        )

    def _create_cod_order(
        self,
        *,
        customer=None,
        state='Karnataka',
        items=None,
        coupon_code='',
        coupon_discount='0.00',
        shipping='100.00',
        wallet='0.00',
    ):
        customer = customer or self.customer
        address = self._create_address(customer, state=state)
        items = items or [(self._create_product('Teak Chair', '1000.00'), 1)]
        order_items = [
            {
                'product': product,
                'quantity': qty,
                'product_name_snapshot': product.name,
                'original_unit_price_inclusive': product.price,
                'discount_percentage_snapshot': product.discount_percentage,
                'unit_price_inclusive': product.calculated_price.selling_price,
                'line_total_inclusive': product.calculated_price.selling_price * qty,
            }
            for product, qty in items
        ]
        subtotal = sum((row['line_total_inclusive'] for row in order_items), Decimal('0.00'))
        shipping_dec = Decimal(str(shipping))
        coupon_dec = Decimal(str(coupon_discount))
        wallet_dec = Decimal(str(wallet))
        payable = subtotal + shipping_dec - coupon_dec - wallet_dec
        order = create_cod_order_with_items(
            customer=customer,
            delivery_address=address,
            items=order_items,
            shipping_amount_inclusive=shipping_dec,
        )
        if coupon_dec > Decimal('0.00') or wallet_dec > Decimal('0.00'):
            # create_cod_order_with_items ignores coupon/wallet kwargs; apply directly
            # so test fixtures satisfy catalog_order_total_matches_parts.
            Order._base_manager.filter(pk=order.pk).update(
                coupon_code_snapshot=coupon_code,
                coupon_discount_inclusive=coupon_dec,
                wallet_amount_inclusive=wallet_dec,
                payable_total_inclusive=payable,
            )
            order.refresh_from_db()
        return order

    def _create_pending_razorpay_order(self):
        address = self._create_address(self.customer)
        product = self._create_product('Oak Desk', '2000.00')
        order = Order.objects.create(
            customer=self.customer,
            delivery_address=address,
            customer_name_snapshot=address.full_name,
            customer_mobile_snapshot=address.phone_number,
            delivery_address_line_1_snapshot=address.address_line_1,
            delivery_address_line_2_snapshot=address.address_line_2,
            delivery_city_snapshot=address.city,
            delivery_state_snapshot=address.state,
            delivery_postal_code_snapshot=address.postal_code,
            delivery_country_snapshot=address.country,
            status=Order.Status.PENDING_PAYMENT,
            payment_method=Order.PaymentMethod.RAZORPAY,
            payment_status=Order.PaymentStatus.PENDING,
            items_subtotal_inclusive=Decimal('2000.00'),
            shipping_amount_inclusive=Decimal('100.00'),
            coupon_discount_inclusive=Decimal('0.00'),
            wallet_amount_inclusive=Decimal('0.00'),
            payable_total_inclusive=Decimal('2100.00'),
        )
        OrderItem.objects.create(
            order=order,
            product=product,
            product_name_snapshot=product.name,
            original_unit_price_inclusive=product.price,
            discount_percentage_snapshot=Decimal('0.00'),
            unit_price_inclusive=product.price,
            quantity=1,
            line_total_inclusive=product.price,
        )
        return order

    def _invoice_url(self, order_id):
        return reverse('customer-order-invoice', kwargs={'order_id': order_id})

    def _pdf_url(self, order_id):
        return reverse('customer-order-invoice-pdf', kwargs={'order_id': order_id})

    def test_missing_store_configuration_returns_409_with_missing_fields(self):
        order = self._create_cod_order()
        response = self.client.get(self._invoice_url(order.pk))

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.data['success'])
        self.assertIn('gstin', response.data['missing_fields'])
        self.assertFalse(OrderInvoice.objects.exists())

    def test_invoice_issuance_is_idempotent_and_enforces_customer_ownership(self):
        _configure_store()
        order = self._create_cod_order()

        first = self.client.get(self._invoice_url(order.pk))
        second = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(
            first.data['invoice']['invoice_number'],
            second.data['invoice']['invoice_number'],
        )
        self.assertEqual(OrderInvoice.objects.count(), 1)
        self.assertEqual(InvoiceSequence.objects.get().next_number, 2)

        # Other customer and unauthenticated/admin access denied.
        other_client = APIClient()
        other_client.force_authenticate(self.other_customer)
        self.assertEqual(other_client.get(self._invoice_url(order.pk)).status_code, 404)
        self.assertEqual(other_client.get(self._pdf_url(order.pk)).status_code, 404)

        anon_client = APIClient()
        self.assertEqual(anon_client.get(self._invoice_url(order.pk)).status_code, 401)

    def test_pending_and_expired_orders_cannot_issue_invoice(self):
        _configure_store()
        pending_order = self._create_pending_razorpay_order()
        response = self.client.get(self._invoice_url(pending_order.pk))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(OrderInvoice.objects.exists())

        # Verify actual expired order row is rejected as ineligible.
        Order._base_manager.filter(pk=pending_order.pk).update(status=Order.Status.EXPIRED)
        expired_response = self.client.get(self._invoice_url(pending_order.pk))
        self.assertEqual(expired_response.status_code, 400)
        self.assertFalse(OrderInvoice.objects.exists())

    def test_snapshots_are_immutable_against_model_queryset_and_live_changes(self):
        _configure_store(store_name='Original Store Name', state='Karnataka')
        product = self._create_product('Walnut Sofa', '1000.00')
        order = self._create_cod_order(items=[(product, 1)])

        first = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(first.status_code, 200)
        invoice = OrderInvoice.objects.get(order=order)

        with self.assertRaises(ValidationError):
            invoice.save()
        with self.assertRaises(ValidationError):
            invoice.delete()
        with self.assertRaises(ValidationError):
            OrderInvoice.objects.filter(pk=invoice.pk).update(invoice_number='TAMPERED')
        with self.assertRaises(ValidationError):
            OrderInvoice.objects.filter(pk=invoice.pk).delete()
        with self.assertRaises(ValidationError):
            OrderInvoice.objects.bulk_create([
                OrderInvoice(
                    order=order,
                    invoice_number='BULK-TAMPERED',
                    sequence_number=999,
                    seller_snapshot={},
                    customer_snapshot={},
                    order_snapshot={},
                    items_snapshot=[],
                    pricing_snapshot={},
                ),
            ])

        # Mutate live store settings & product price/name; invoice snapshot stays unchanged.
        _configure_store(store_name='Renamed Store', state='Maharashtra', gstin='27ABCDE1234F1Z5')
        self.customer.email = 'changed-email@example.com'
        self.customer.save(update_fields=['email'])

        reloaded = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(reloaded.status_code, 200)
        self.assertEqual(reloaded.data['invoice']['seller']['store_name'], 'Original Store Name')
        self.assertEqual(reloaded.data['invoice']['customer']['email'], 'inv-customer@example.com')

    def test_intra_state_cgst_sgst_and_shipping_excluded_from_gst(self):
        _configure_store(state='Karnataka')
        # Net product = 1180.00 -> taxable = 1000.00, GST = 180.00 (CGST 90 + SGST 90).
        product = self._create_product('Brass Lamp', '1180.00')
        order = self._create_cod_order(
            state='Karnataka',
            items=[(product, 1)],
            shipping='100.00',
        )

        response = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(response.status_code, 200, response.data)
        pricing = response.data['invoice']['pricing']

        self.assertEqual(pricing['tax_type'], 'intra_state')
        self.assertEqual(Decimal(pricing['taxable_value']), Decimal('1000.00'))
        self.assertEqual(Decimal(pricing['cgst_amount']), Decimal('90.00'))
        self.assertEqual(Decimal(pricing['sgst_amount']), Decimal('90.00'))
        self.assertEqual(Decimal(pricing['igst_amount']), Decimal('0.00'))
        self.assertEqual(Decimal(pricing['total_gst_amount']), Decimal('180.00'))
        self.assertEqual(Decimal(pricing['shipping_amount_inclusive']), Decimal('100.00'))
        self.assertEqual(Decimal(pricing['shipping_gst_amount']), Decimal('0.00'))
        self.assertEqual(Decimal(pricing['final_order_amount_inclusive']), Decimal('1280.00'))

    def test_gst_classification_uses_canonical_codes_and_falls_back_for_legacy_values(self):
        _configure_store(state='Karnataka')
        product = self._create_product('Canonical State Chair', '1180.00')

        # Order snapshot storing official code '29' matches seller 'Karnataka' (29) -> intra-state.
        code_order = self._create_cod_order(state='Karnataka', items=[(product, 1)])
        Order._base_manager.filter(pk=code_order.pk).update(delivery_state_snapshot='29')
        code_resp = self.client.get(self._invoice_url(code_order.pk))
        self.assertEqual(code_resp.status_code, 200, code_resp.data)
        self.assertEqual(code_resp.data['invoice']['pricing']['tax_type'], 'intra_state')

        # Unrecognized legacy misspelled snapshot does not crash; falls back to normalized comparison.
        legacy_order = self._create_cod_order(state='Karnataka', items=[(product, 1)])
        Order._base_manager.filter(pk=legacy_order.pk).update(delivery_state_snapshot='Karnadaka')
        legacy_resp = self.client.get(self._invoice_url(legacy_order.pk))
        self.assertEqual(legacy_resp.status_code, 200, legacy_resp.data)
        self.assertEqual(legacy_resp.data['invoice']['pricing']['tax_type'], 'inter_state')

    def test_inter_state_igst_coupon_allocation_and_reconciled_per_item_gst(self):
        _configure_store(state='Karnataka')
        # Three equal items summing to 1000.00 after 100.00 coupon forces rounding remainders.
        p1 = self._create_product('Chair A', '300.00')
        p2 = self._create_product('Chair B', '300.00')
        p3 = self._create_product('Chair C', '500.00')
        order = self._create_cod_order(
            state='Kerala',
            items=[(p1, 1), (p2, 1), (p3, 1)],
            coupon_code='SAVE100',
            coupon_discount='100.00',
            shipping='100.00',
        )

        response = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(response.status_code, 200, response.data)
        inv = response.data['invoice']
        pricing = inv['pricing']
        items = inv['items']

        self.assertEqual(pricing['tax_type'], 'inter_state')
        self.assertEqual(Decimal(pricing['cgst_amount']), Decimal('0.00'))
        self.assertEqual(Decimal(pricing['sgst_amount']), Decimal('0.00'))
        self.assertEqual(Decimal(pricing['igst_amount']), Decimal(pricing['total_gst_amount']))
        self.assertEqual(
            sum((Decimal(row['coupon_discount_share_inclusive']) for row in items), Decimal('0.00')),
            Decimal('100.00'),
        )
        self.assertEqual(
            sum((Decimal(row['taxable_value']) for row in items), Decimal('0.00')),
            Decimal(pricing['taxable_value']),
        )
        self.assertEqual(
            sum((Decimal(row['igst_amount']) for row in items), Decimal('0.00')),
            Decimal(pricing['igst_amount']),
        )
        self.assertEqual(
            sum((Decimal(row['total_gst_amount']) for row in items), Decimal('0.00')),
            Decimal(pricing['total_gst_amount']),
        )
        for row in items:
            self.assertEqual(
                Decimal(row['taxable_value']) + Decimal(row['total_gst_amount']),
                Decimal(row['final_item_total_inclusive']),
            )

    def test_intra_state_item_tax_allocation_matches_order_totals(self):
        items = [
            {'final_item_total_inclusive': '33.33'},
            {'final_item_total_inclusive': '33.33'},
            {'final_item_total_inclusive': '33.34'},
        ]
        pricing = {
            'net_product_amount_inclusive': '100.00',
            'taxable_value': '84.75',
            'cgst_amount': '7.62',
            'sgst_amount': '7.63',
            'igst_amount': '0.00',
            'tax_type': 'intra_state',
        }
        reconciled = allocate_item_tax_breakdown(items_snapshot=items, pricing_snapshot=pricing)
        self.assertEqual(
            sum((Decimal(r['taxable_value']) for r in reconciled), Decimal('0.00')),
            Decimal('84.75'),
        )
        self.assertEqual(
            sum((Decimal(r['cgst_amount']) for r in reconciled), Decimal('0.00')),
            Decimal('7.62'),
        )
        self.assertEqual(
            sum((Decimal(r['sgst_amount']) for r in reconciled), Decimal('0.00')),
            Decimal('7.63'),
        )

    def test_zero_total_final_item_and_all_zero_items_tax_allocation(self):
        items = [
            {'final_item_total_inclusive': '33.33'},
            {'final_item_total_inclusive': '66.67'},
            {'final_item_total_inclusive': '0.00'},
        ]
        pricing = {
            'net_product_amount_inclusive': '100.00',
            'taxable_value': '84.75',
            'cgst_amount': '7.62',
            'sgst_amount': '7.63',
            'igst_amount': '0.00',
            'tax_type': 'intra_state',
        }
        reconciled = allocate_item_tax_breakdown(items_snapshot=items, pricing_snapshot=pricing)
        self.assertEqual(Decimal(reconciled[2]['taxable_value']), Decimal('0.00'))
        self.assertEqual(Decimal(reconciled[2]['cgst_amount']), Decimal('0.00'))
        self.assertEqual(Decimal(reconciled[2]['sgst_amount']), Decimal('0.00'))
        self.assertEqual(Decimal(reconciled[2]['igst_amount']), Decimal('0.00'))
        self.assertEqual(Decimal(reconciled[2]['total_gst_amount']), Decimal('0.00'))
        self.assertEqual(
            sum((Decimal(r['taxable_value']) for r in reconciled), Decimal('0.00')),
            Decimal('84.75'),
        )
        self.assertEqual(
            sum((Decimal(r['cgst_amount']) for r in reconciled), Decimal('0.00')),
            Decimal('7.62'),
        )
        self.assertEqual(
            sum((Decimal(r['sgst_amount']) for r in reconciled), Decimal('0.00')),
            Decimal('7.63'),
        )
        self.assertEqual(
            sum((Decimal(r['total_gst_amount']) for r in reconciled), Decimal('0.00')),
            Decimal('15.25'),
        )
        for row in reconciled:
            for key in ('taxable_value', 'cgst_amount', 'sgst_amount', 'igst_amount', 'total_gst_amount'):
                self.assertGreaterEqual(Decimal(row[key]), Decimal('0.00'))
            self.assertEqual(
                Decimal(row['taxable_value']) + Decimal(row['total_gst_amount']),
                Decimal(row['final_item_total_inclusive']),
            )

        all_zero = allocate_item_tax_breakdown(
            items_snapshot=[
                {'final_item_total_inclusive': '0.00'},
                {'final_item_total_inclusive': '0.00'},
            ],
            pricing_snapshot={
                'net_product_amount_inclusive': '0.00',
                'taxable_value': '0.00',
                'cgst_amount': '0.00',
                'sgst_amount': '0.00',
                'igst_amount': '0.00',
                'tax_type': 'inter_state',
            },
        )
        for row in all_zero:
            for key in ('taxable_value', 'cgst_amount', 'sgst_amount', 'igst_amount', 'total_gst_amount'):
                self.assertEqual(Decimal(row[key]), Decimal('0.00'))

    def test_integrity_error_without_existing_order_invoice_raises_conflict_not_404(self):
        _configure_store()
        order = self._create_cod_order()

        with patch.object(
            OrderInvoice.objects,
            'create',
            side_effect=IntegrityError('sequence collision'),
        ):
            with self.assertRaises(InvoiceIssuanceConflictError):
                get_or_issue_invoice_for_customer(order_id=order.pk, customer=self.customer)

        with patch.object(
            OrderInvoice.objects,
            'create',
            side_effect=IntegrityError('sequence collision'),
        ):
            response = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(response.status_code, 409)

    def test_cancelled_unpaid_cod_order_has_zero_outstanding_amount(self):
        _configure_store()
        order = self._create_cod_order(wallet='0.00')
        order.transition_to(
            Order.Status.CANCELLED,
            actor=self.customer,
            reason='Ordered by mistake',
            idempotency_key=uuid4(),
            source=OrderStatusHistory.ActorType.CUSTOMER,
        )

        response = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(response.status_code, 200, response.data)
        live = response.data['invoice']['live_status']
        self.assertEqual(live['order_status'], Order.Status.CANCELLED)
        self.assertEqual(live['payment_status'], Order.PaymentStatus.PENDING)
        self.assertEqual(Decimal(live['amount_paid']), Decimal('0.00'))
        self.assertEqual(Decimal(live['amount_outstanding']), Decimal('0.00'))

    def test_refund_summary_is_exposed_separately_for_paid_and_refunded_states(self):
        _configure_store()
        order = self._create_cod_order()
        # Verify uncollected COD shows outstanding payable.
        unpaid = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(Decimal(unpaid.data['invoice']['live_status']['amount_paid']), Decimal('0.00'))
        self.assertEqual(
            Decimal(unpaid.data['invoice']['live_status']['amount_outstanding']),
            order.payable_total_inclusive,
        )

        # Record valid COD collection through the real Order lifecycle and service.
        for next_status in (
            Order.Status.PROCESSING,
            Order.Status.SHIPPED,
            Order.Status.OUT_FOR_DELIVERY,
        ):
            order = order.transition_to(
                next_status,
                actor=self.admin,
                idempotency_key=uuid4(),
                source=OrderStatusHistory.ActorType.ADMIN,
            )
        order = order.record_cod_collection(actor=self.admin, idempotency_key=uuid4())
        paid = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(
            Decimal(paid.data['invoice']['live_status']['amount_paid']),
            order.payable_total_inclusive,
        )
        self.assertEqual(Decimal(paid.data['invoice']['live_status']['amount_outstanding']), Decimal('0.00'))

        # Create a real paid Razorpay order and cancel it through the Admin
        # lifecycle so CustomerRefundRequest is created legitimately.
        rz_address = self._create_address(self.customer)
        product = self._create_product('Refund Bench', '1000.00')
        rz_order = create_legacy_pending_order(
            customer=self.customer,
            address=rz_address,
            product=product,
            quantity=1,
            shipping=Decimal('100.00'),
        )
        attempt = rz_order.payment_attempts.get()
        attempt.provider_order_id = f'inv-refund-order-{uuid4().hex}'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        record_verified_online_payment(
            order_id=rz_order.pk,
            provider_reference=f'inv-refund-capture-{uuid4().hex}',
            provider_event_id=f'inv-refund-event-{uuid4().hex}',
            payment_attempt_id=attempt.pk,
        )
        rz_order.refresh_from_db()
        rz_order = rz_order.transition_to(
            Order.Status.CANCELLED,
            actor=self.admin,
            reason='Ordered by mistake',
            idempotency_key=uuid4(),
            source=OrderStatusHistory.ActorType.ADMIN,
        )
        refund_resp = self.client.get(self._invoice_url(rz_order.pk))
        self.assertEqual(refund_resp.status_code, 200, refund_resp.data)
        live_status = refund_resp.data['invoice']['live_status']
        self.assertEqual(Decimal(live_status['amount_paid']), rz_order.payable_total_inclusive)
        self.assertEqual(Decimal(live_status['amount_outstanding']), Decimal('0.00'))
        summary = live_status['refund_summary']
        self.assertIsNotNone(summary)
        self.assertEqual(Decimal(summary['amount']), Decimal('1100.00'))
        self.assertEqual(summary['status'], CustomerRefundRequest.Status.PENDING_REVIEW)

    def test_pdf_generation_headers_xml_escape_no_http_and_multipage(self):
        _configure_store(
            store_name='IDL Furniture & Decor',
            logo=_make_logo_upload('idl-logo.png'),
        )
        # Create 35 items (35 * 100 + 100 shipping = 3600 <= COD limit) to force multi-page A4 PDF.
        items = [
            (self._create_product(f'Artisan Item & Edition {i}', '100.00'), 1)
            for i in range(1, 36)
        ]
        order = self._create_cod_order(items=items)

        with patch('urllib.request.urlopen', side_effect=AssertionError('External HTTP forbidden')):
            response = self.client.get(self._pdf_url(order.pk))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('attachment; filename="invoice-', response['Content-Disposition'])
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertTrue(response['X-Invoice-Number'].startswith('IDL-'))
        self.assertTrue(response.content.startswith(b'%PDF-'))

        pdf_text, page_count = _extract_pdf_text_and_page_count(response.content)
        self.assertGreaterEqual(page_count, 2)
        self.assertIn('TAX INVOICE', pdf_text)
        self.assertIn('IDL Furniture & Decor', pdf_text)
        self.assertIn(response['X-Invoice-Number'], pdf_text)
        self.assertIn('Page 1 of', pdf_text)

    def test_pdf_renders_cleanly_when_stored_logo_is_missing(self):
        config = _configure_store(logo=_make_logo_upload('vanishing-logo.png'))
        logo_name = config.store_logo.name
        order = self._create_cod_order()
        # Issue invoice first, then remove the file behind storage's back.
        self.assertEqual(self.client.get(self._invoice_url(order.pk)).status_code, 200)
        config.store_logo.storage.delete(logo_name)

        with patch('urllib.request.urlopen', side_effect=AssertionError('External HTTP forbidden')):
            response = self.client.get(self._pdf_url(order.pk))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF-'))

    def _deliver_cod_order(self, order, collect=True):
        for next_status in (
            Order.Status.PROCESSING,
            Order.Status.SHIPPED,
            Order.Status.OUT_FOR_DELIVERY,
            Order.Status.DELIVERED,
        ):
            order = order.transition_to(
                next_status,
                actor=self.admin,
                idempotency_key=uuid4(),
                source=OrderStatusHistory.ActorType.ADMIN,
            )
        if collect:
            order = order.record_cod_collection(actor=self.admin, idempotency_key=uuid4())
        return order

    def test_return_request_partial_and_full_refunds_appear_on_invoice_json_and_pdf(self):
        _configure_store()

        # Partial refund (customer preference: no shipping refund, snapshot stays frozen).
        partial_product = self._create_product('Return Partial Chair', '1000.00')
        partial_order = self._create_cod_order(items=[(partial_product, 2)])
        partial_order = self._deliver_cod_order(partial_order, collect=True)
        issued_before = self.client.get(self._invoice_url(partial_order.pk))
        self.assertEqual(issued_before.status_code, 200)
        frozen_pricing = issued_before.data['invoice']['pricing']

        partial_item = partial_order.items.get()
        partial_req = create_return_request(
            order_id=partial_order.pk,
            customer=self.customer,
            items=[{'order_item_id': partial_item.pk, 'quantity': 2, 'reason': 'No longer needed'}],
            idempotency_key=uuid4(),
        )
        partial_ri = partial_req.items.get()
        approve_return_request(
            return_id=partial_req.pk,
            actor=self.admin,
            item_decisions=[{
                'item_id': partial_ri.pk,
                'accepted_quantity': 2,
                'rejected_quantity': 0,
                'saleable_quantity': 2,
                'is_saleable': True,
            }],
            inspection_notes='Condition OK',
        )

        partial_resp = self.client.get(self._invoice_url(partial_order.pk))
        self.assertEqual(partial_resp.status_code, 200, partial_resp.data)
        self.assertEqual(partial_resp.data['invoice']['pricing'], frozen_pricing)
        partial_live = partial_resp.data['invoice']['live_status']
        self.assertEqual(partial_live['payment_status'], Order.PaymentStatus.PARTIALLY_REFUNDED)
        self.assertEqual(partial_live['amount_paid'], '2100.00')
        self.assertEqual(partial_live['amount_outstanding'], '0.00')
        partial_summary = partial_live['refund_summary']
        self.assertEqual(partial_summary['source'], 'return_request')
        self.assertEqual(partial_summary['status'], 'approved')
        self.assertEqual(partial_summary['amount'], '2000.00')
        self.assertEqual(partial_summary['product_refund_amount'], '2000.00')
        self.assertEqual(partial_summary['shipping_refund_amount'], '0.00')
        self.assertTrue(partial_summary['wallet_credited'])
        self.assertIsNotNone(partial_summary['requested_at'])
        self.assertIsNotNone(partial_summary['decided_at'])

        partial_pdf = self.client.get(self._pdf_url(partial_order.pk))
        self.assertEqual(partial_pdf.status_code, 200)
        raw_partial_text, _ = _extract_pdf_text_and_page_count(partial_pdf.content)
        partial_text = _normalize_pdf_text(raw_partial_text)
        self.assertIn('Separate Return Record', partial_text)
        self.assertIn('Credited to Internal Wallet', partial_text)
        self.assertIn('Product Rs. 2,000.00', partial_text)
        self.assertIn('Shipping Rs. 0.00', partial_text)
        self.assertIn('no Razorpay provider refund', partial_text)

        # Full refund (company fault: includes original shipping).
        full_product = self._create_product('Return Full Table', '1000.00')
        full_order = self._create_cod_order(items=[(full_product, 1)])
        full_order = self._deliver_cod_order(full_order, collect=True)
        full_item = full_order.items.get()
        full_req = create_return_request(
            order_id=full_order.pk,
            customer=self.customer,
            items=[{'order_item_id': full_item.pk, 'quantity': 1, 'reason': 'Damaged or defective'}],
            idempotency_key=uuid4(),
        )
        full_ri = full_req.items.get()
        approve_return_request(
            return_id=full_req.pk,
            actor=self.admin,
            item_decisions=[{
                'item_id': full_ri.pk,
                'accepted_quantity': 1,
                'rejected_quantity': 0,
                'saleable_quantity': 0,
                'is_saleable': False,
            }],
        )

        full_resp = self.client.get(self._invoice_url(full_order.pk))
        self.assertEqual(full_resp.status_code, 200)
        full_live = full_resp.data['invoice']['live_status']
        self.assertEqual(full_live['payment_status'], Order.PaymentStatus.REFUNDED)
        self.assertEqual(full_live['amount_paid'], '1100.00')
        self.assertEqual(full_live['amount_outstanding'], '0.00')
        full_summary = full_live['refund_summary']
        self.assertEqual(full_summary['source'], 'return_request')
        self.assertEqual(full_summary['amount'], '1100.00')
        self.assertEqual(full_summary['product_refund_amount'], '1000.00')
        self.assertEqual(full_summary['shipping_refund_amount'], '100.00')
        self.assertTrue(full_summary['wallet_credited'])

        full_pdf = self.client.get(self._pdf_url(full_order.pk))
        self.assertEqual(full_pdf.status_code, 200)
        raw_full_text, _ = _extract_pdf_text_and_page_count(full_pdf.content)
        full_text = _normalize_pdf_text(raw_full_text)
        self.assertIn('Total Rs. 1,100.00', full_text)
        self.assertIn('Product Rs. 1,000.00', full_text)
        self.assertIn('Shipping Rs. 100.00', full_text)

    def test_return_request_pending_rejected_and_zero_value_on_invoice_json_and_pdf(self):
        _configure_store()

        # Pending review
        pending_product = self._create_product('Pending Return Item', '500.00')
        pending_order = self._create_cod_order(items=[(pending_product, 1)])
        pending_order = self._deliver_cod_order(pending_order, collect=True)
        pending_item = pending_order.items.get()
        create_return_request(
            order_id=pending_order.pk,
            customer=self.customer,
            items=[{'order_item_id': pending_item.pk, 'quantity': 1, 'reason': 'No longer needed'}],
            idempotency_key=uuid4(),
        )
        pending_resp = self.client.get(self._invoice_url(pending_order.pk))
        pending_summary = pending_resp.data['invoice']['live_status']['refund_summary']
        self.assertEqual(pending_summary['source'], 'return_request')
        self.assertEqual(pending_summary['status'], 'pending_review')
        self.assertEqual(pending_summary['amount'], '0.00')
        self.assertFalse(pending_summary['wallet_credited'])
        self.assertIsNone(pending_summary['decided_at'])
        raw_pending_text, _ = _extract_pdf_text_and_page_count(self.client.get(self._pdf_url(pending_order.pk)).content)
        pending_text = _normalize_pdf_text(raw_pending_text)
        self.assertIn('Pending Admin Review', pending_text)

        # Rejected
        rejected_product = self._create_product('Rejected Return Item', '500.00')
        rejected_order = self._create_cod_order(items=[(rejected_product, 1)])
        rejected_order = self._deliver_cod_order(rejected_order, collect=True)
        rejected_item = rejected_order.items.get()
        rejected_req = create_return_request(
            order_id=rejected_order.pk,
            customer=self.customer,
            items=[{'order_item_id': rejected_item.pk, 'quantity': 1, 'reason': 'No longer needed'}],
            idempotency_key=uuid4(),
        )
        reject_return_request(
            return_id=rejected_req.pk,
            actor=self.admin,
            rejection_reason='Used condition',
        )
        rejected_resp = self.client.get(self._invoice_url(rejected_order.pk))
        rejected_summary = rejected_resp.data['invoice']['live_status']['refund_summary']
        self.assertEqual(rejected_summary['source'], 'return_request')
        self.assertEqual(rejected_summary['status'], 'rejected')
        self.assertEqual(rejected_summary['amount'], '0.00')
        self.assertFalse(rejected_summary['wallet_credited'])
        self.assertIsNotNone(rejected_summary['decided_at'])
        raw_rejected_text, _ = _extract_pdf_text_and_page_count(self.client.get(self._pdf_url(rejected_order.pk)).content)
        rejected_text = _normalize_pdf_text(raw_rejected_text)
        self.assertIn('Rejected (No Refund Issued)', rejected_text)
        self.assertIn('no Wallet refund was issued', rejected_text)

        # Approved zero-value return (no Wallet credit due)
        zero_product = self._create_product('Zero Return Item', '500.00')
        zero_order = self._create_cod_order(items=[(zero_product, 1)], shipping=Decimal('0.00'))
        zero_order = self._deliver_cod_order(zero_order, collect=True)
        zero_item = zero_order.items.get()
        zero_req = create_return_request(
            order_id=zero_order.pk,
            customer=self.customer,
            items=[{'order_item_id': zero_item.pk, 'quantity': 1, 'reason': 'No longer needed'}],
            idempotency_key=uuid4(),
        )
        zero_ri = zero_req.items.get()
        with patch(
            'apps.returns_refunds.return_services._allocate_coupon_shares',
            return_value={zero_item.pk: zero_item.line_total_inclusive},
        ):
            approve_return_request(
                return_id=zero_req.pk,
                actor=self.admin,
                item_decisions=[{
                    'item_id': zero_ri.pk,
                    'accepted_quantity': 1,
                    'rejected_quantity': 0,
                    'saleable_quantity': 0,
                    'is_saleable': False,
                }],
            )
        zero_resp = self.client.get(self._invoice_url(zero_order.pk))
        zero_summary = zero_resp.data['invoice']['live_status']['refund_summary']
        self.assertEqual(zero_summary['source'], 'return_request')
        self.assertEqual(zero_summary['status'], 'approved')
        self.assertEqual(zero_summary['amount'], '0.00')
        self.assertEqual(zero_summary['product_refund_amount'], '0.00')
        self.assertEqual(zero_summary['shipping_refund_amount'], '0.00')
        self.assertFalse(zero_summary['wallet_credited'])
        raw_zero_text, _ = _extract_pdf_text_and_page_count(self.client.get(self._pdf_url(zero_order.pk)).content)
        zero_text = _normalize_pdf_text(raw_zero_text)
        self.assertIn('Approved - No Refund Due', zero_text)
        self.assertNotIn('Wallet Credit Pending', zero_text)

    def test_invoice_reconciles_product_offer_coupon_wallet_discounts_and_survives_offer_changes(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.cart.models import Cart, CartItem
        from apps.checkout.services import create_order_from_cart
        from apps.coupons.models import Coupon
        from apps.offers.models import Offer
        from apps.payments.models import PaymentAttempt
        from apps.payments.services import record_verified_checkout_intent_capture
        from apps.wallet.models import WalletTransaction
        from apps.wallet.services import credit_wallet

        _configure_store(state='Karnataka')
        CommerceConfiguration.objects.update_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        now = timezone.now()
        product = self._create_product('Diwali Teak Sofa', '6000.00', discount='10.00', stock=10)
        offer = Offer.objects.create(
            name='Diwali Teak Offer',
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal('300.00'),
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            is_active=True,
        )
        offer.eligible_products.add(product)
        Coupon.objects.create(
            code='TENOFF',
            discount_type=Coupon.DiscountType.PERCENTAGE,
            discount_value=Decimal('10.00'),
        )
        credit_wallet(
            customer=self.customer,
            amount=Decimal('1000.00'),
            reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
            idempotency_key=uuid4(),
            reference_type='test_refund',
            reference_id='invoice-offer-wallet-seed',
        )
        cart = Cart.objects.create(customer=self.customer)
        CartItem.objects.create(cart=cart, product=product, quantity=2)

        # Normal online CheckoutIntent flow:
        # 2 * (6000 - 10% = 5400 - 300 offer = 5100) = 10200; - 1020 coupon + 100 shipping - 500 wallet = 8780
        address = self._create_address(self.customer, state='Karnataka')
        intent = create_order_from_cart(
            customer=self.customer,
            delivery_address=address,
            payment_method=Order.PaymentMethod.RAZORPAY,
            coupon_code='TENOFF',
            wallet_amount_inclusive=Decimal('500.00'),
            idempotency_key=uuid4(),
        )
        attempt = PaymentAttempt.objects.get(checkout_intent=intent)
        attempt.provider_order_id = f'order_invoice_offer_{intent.pk}'
        attempt.save(update_fields={'provider_order_id', 'updated_at'})
        order = record_verified_checkout_intent_capture(
            intent_id=intent.pk,
            payment_attempt_id=attempt.pk,
            provider_reference=f'capture-invoice-offer-{intent.pk}',
            provider_event_id=f'event-invoice-offer-{intent.pk}',
            captured_amount=intent.razorpay_amount_inclusive,
            provider_order_id=attempt.provider_order_id,
            captured_currency=attempt.currency,
        )
        self.assertEqual(intent.razorpay_amount_inclusive, Decimal('8780.00'))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)

        initial_resp = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(initial_resp.status_code, 200)
        initial_invoice = initial_resp.data['invoice']
        pricing = initial_invoice['pricing']
        self.assertEqual(pricing['original_items_subtotal_inclusive'], '12000.00')
        self.assertEqual(pricing['product_discount_inclusive'], '1200.00')
        self.assertEqual(pricing['offer_discount_inclusive'], '600.00')
        self.assertEqual(pricing['items_subtotal_inclusive'], '10200.00')
        self.assertEqual(pricing['coupon_code'], 'TENOFF')
        self.assertEqual(pricing['coupon_discount_inclusive'], '1020.00')
        self.assertEqual(pricing['net_product_amount_inclusive'], '9180.00')
        self.assertEqual(pricing['shipping_amount_inclusive'], '100.00')
        self.assertEqual(pricing['shipping_gst_amount'], '0.00')
        self.assertEqual(pricing['final_order_amount_inclusive'], '9280.00')
        self.assertEqual(pricing['wallet_amount_inclusive'], '500.00')
        self.assertEqual(pricing['payable_total_inclusive'], '8780.00')
        self.assertEqual(pricing['taxable_value'], '7779.66')
        self.assertEqual(pricing['total_gst_amount'], '1400.34')
        self.assertEqual(pricing['cgst_amount'], '700.17')
        self.assertEqual(pricing['sgst_amount'], '700.17')

        item_snap = initial_invoice['items'][0]
        self.assertEqual(item_snap['offer_id'], offer.pk)
        self.assertEqual(item_snap['offer_name'], 'Diwali Teak Offer')
        self.assertEqual(item_snap['product_discount_inclusive'], '1200.00')
        self.assertEqual(item_snap['offer_discount_inclusive'], '600.00')
        self.assertEqual(item_snap['coupon_discount_share_inclusive'], '1020.00')
        self.assertEqual(item_snap['final_item_total_inclusive'], '9180.00')

        # Edit, deactivate, and expire the live Offer.
        offer.name = 'Mutated Offer'
        offer.discount_value = Decimal('999.00')
        offer.is_active = False
        offer.starts_at = now - timedelta(days=5)
        offer.ends_at = now - timedelta(days=2)
        offer.save()

        refetched_resp = self.client.get(self._invoice_url(order.pk))
        self.assertEqual(refetched_resp.status_code, 200)
        refetched_invoice = refetched_resp.data['invoice']
        self.assertEqual(refetched_invoice['invoice_number'], initial_invoice['invoice_number'])
        self.assertEqual(refetched_invoice['pricing'], pricing)
        self.assertEqual(refetched_invoice['items'], initial_invoice['items'])

        pdf_resp = self.client.get(self._pdf_url(order.pk))
        self.assertEqual(pdf_resp.status_code, 200)
        raw_pdf_text, _ = _extract_pdf_text_and_page_count(pdf_resp.content)
        pdf_text = _normalize_pdf_text(raw_pdf_text)
        self.assertIn('Diwali Teak Offer', pdf_text)
        self.assertIn('Product Discount', pdf_text)
        self.assertIn('-Rs. 1,200.00', pdf_text)
        self.assertIn('Offer Discount', pdf_text)
        self.assertIn('-Rs. 600.00', pdf_text)
        self.assertIn('Coupon Discount (TENOFF)', pdf_text)
        self.assertIn('-Rs. 1,020.00', pdf_text)
        self.assertIn('Shipping Charge (No GST)', pdf_text)
        self.assertIn('Rs. 100.00', pdf_text)
        self.assertIn('Wallet Contribution', pdf_text)
        self.assertIn('-Rs. 500.00', pdf_text)
        self.assertIn('Final Payable Amount', pdf_text)
        self.assertIn('Rs. 8,780.00', pdf_text)
        self.assertNotIn('Mutated Offer', pdf_text)


class InvoiceConcurrencyTests(TransactionTestCase):
    """PostgreSQL-only concurrency tests for sequential numbering & duplicate issuance."""

    def test_concurrent_requests_issue_one_invoice_with_unique_sequence(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires PostgreSQL row locking semantics.')

        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        _configure_store()
        customer = User.objects.create_user(
            username='conc-inv-customer',
            email='conc-inv-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Conc Buyer',
            phone_number='9876543210',
            address_line_1='10 Race Street',
            city='Bengaluru',
            state='Karnataka',
            postal_code='560001',
            country='India',
        )
        category = Category.objects.create(name='Conc Category')
        product = Product.objects.create(
            name='Conc Table',
            price=Decimal('1000.00'),
            category=category,
            stock_quantity=10,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        order = create_cod_order_with_items(
            customer=customer,
            delivery_address=address,
            items=[{
                'product': product,
                'quantity': 1,
            }],
            shipping_amount_inclusive=Decimal('100.00'),
        )
        barrier = Barrier(2)
        url = reverse('customer-order-invoice', kwargs={'order_id': order.pk})

        def worker(_):
            close_old_connections()
            client = APIClient()
            client.force_authenticate(customer)
            barrier.wait(timeout=5)
            try:
                resp = client.get(url)
                return resp.status_code, resp.data.get('invoice', {}).get('invoice_number')
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, [1, 2]))

        self.assertEqual([code for code, _ in results], [200, 200])
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(OrderInvoice.objects.count(), 1)
        self.assertEqual(InvoiceSequence.objects.get().next_number, 2)

    def test_concurrent_two_orders_issue_unique_sequential_invoices(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Requires PostgreSQL row locking semantics.')

        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={'shipping_amount_inclusive': Decimal('100.00')},
        )
        _configure_store()
        customer = User.objects.create_user(
            username='seq-inv-customer',
            email='seq-inv-customer@example.com',
            password='SecurePassword123!',
            role='customer',
        )
        address = Address.objects.create(
            user=customer,
            full_name='Seq Buyer',
            phone_number='9876543210',
            address_line_1='20 Sequence Road',
            city='Bengaluru',
            state='Karnataka',
            postal_code='560001',
            country='India',
        )
        category = Category.objects.create(name='Seq Category')
        product = Product.objects.create(
            name='Seq Lamp',
            price=Decimal('1000.00'),
            category=category,
            stock_quantity=10,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        order_one = create_cod_order_with_items(
            customer=customer,
            delivery_address=address,
            items=[{'product': product, 'quantity': 1}],
            shipping_amount_inclusive=Decimal('100.00'),
        )
        order_two = create_cod_order_with_items(
            customer=customer,
            delivery_address=address,
            items=[{'product': product, 'quantity': 1}],
            shipping_amount_inclusive=Decimal('100.00'),
        )
        barrier = Barrier(2)

        def worker(order_id):
            close_old_connections()
            client = APIClient()
            client.force_authenticate(customer)
            url = reverse('customer-order-invoice', kwargs={'order_id': order_id})
            barrier.wait(timeout=5)
            try:
                resp = client.get(url)
                invoice_data = resp.data.get('invoice', {})
                return (
                    order_id,
                    resp.status_code,
                    invoice_data.get('invoice_number'),
                    invoice_data.get('order', {}).get('order_id'),
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, [order_one.pk, order_two.pk]))

        self.assertEqual([status_code for _, status_code, _, _ in results], [200, 200])
        self.assertEqual(OrderInvoice.objects.count(), 2)
        self.assertEqual(InvoiceSequence.objects.get().next_number, 3)

        returned_numbers = {inv_number for _, _, inv_number, _ in results}
        self.assertEqual(len(returned_numbers), 2)
        for req_order_id, _, inv_number, resp_order_id in results:
            self.assertEqual(resp_order_id, req_order_id)
            stored = OrderInvoice.objects.get(order_id=req_order_id)
            self.assertEqual(stored.invoice_number, inv_number)

        sequences = sorted(OrderInvoice.objects.values_list('sequence_number', flat=True))
        self.assertEqual(sequences, [1, 2])
        suffixes = sorted(num.rsplit('-', 1)[-1] for num in returned_numbers)
        self.assertEqual(suffixes, ['000001', '000002'])
