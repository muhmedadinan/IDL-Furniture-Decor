"""Independently verify and reconcile a captured legacy Order payment."""

import re
from decimal import Decimal
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from apps.orders.models import Order
from apps.payments.models import PaymentAttempt, PaymentEvent
from apps.payments.razorpay_provider import (
    RazorpayAPIError,
    RazorpayClient,
    RazorpayConfigurationError,
    RazorpayTransportError,
    get_razorpay_config,
)
from apps.payments.services import record_verified_online_payment


PROVIDER_ID = re.compile(r'^[A-Za-z0-9_]{1,128}$')


class Command(BaseCommand):
    help = 'Independently verify and reconcile a captured legacy Razorpay Order payment.'

    def add_arguments(self, parser):
        parser.add_argument('--order-number', required=True, help='IDL public order UUID.')
        parser.add_argument('--payment-id', required=True, help='Razorpay payment identifier.')
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry-run', action='store_true', help='Verify provider and matching legacy Order state without writes.')
        mode.add_argument('--confirm', action='store_true', help='Record the verified capture and fulfil or credit Wallet atomically.')

    def handle(self, *args, **options):
        try:
            order_number = UUID(options['order_number'])
        except (ValueError, TypeError, AttributeError):
            raise CommandError('--order-number must be a valid order UUID.') from None
        payment_id = options['payment_id'].strip()
        if not PROVIDER_ID.fullmatch(payment_id):
            raise CommandError('--payment-id must be a valid provider identifier.')
        order = Order.objects.filter(order_number=order_number).first()
        if order is None:
            raise CommandError('No Order was found for that order number.')
        if order.payment_method != Order.PaymentMethod.RAZORPAY:
            raise CommandError('The Order is not a Razorpay Order.')
        try:
            payment = RazorpayClient(get_razorpay_config()).fetch_payment(payment_id)
        except (RazorpayConfigurationError, RazorpayAPIError, RazorpayTransportError):
            raise CommandError('Razorpay payment could not be independently verified; no records were changed.') from None
        if (not isinstance(payment, dict) or payment.get('id') != payment_id
                or payment.get('status') != 'captured' or payment.get('currency') != 'INR'
                or type(payment.get('amount')) is not int or payment['amount'] <= 0):
            raise CommandError('Razorpay does not report a valid captured INR payment; no records were changed.')
        provider_order_id = payment.get('order_id')
        attempt = PaymentAttempt.objects.filter(
            order=order, provider='razorpay', provider_order_id=provider_order_id,
        ).first()
        if attempt is None:
            raise CommandError('No matching Order payment attempt was found; manual reconciliation is required.')
        amount = Decimal(payment['amount']) / Decimal(100)
        if amount != attempt.amount or attempt.amount != order.payable_total_inclusive:
            raise CommandError('Provider amount does not match the legacy Order payment attempt.')
        if options['dry_run'] or not options['confirm']:
            self.stdout.write('DRY RUN: captured provider payment matches the legacy Order attempt. No records were changed.')
            return
        existing = PaymentEvent.objects.filter(provider='razorpay', provider_capture_id=payment_id).first()
        if existing:
            if existing.order_id != order.pk:
                raise CommandError('This capture belongs to another record; manual reconciliation is required.')
            self.stdout.write(f'Capture already reconciled: {existing.processing_status}. No duplicate action was taken.')
            return
        result = record_verified_online_payment(
            order_id=order.pk,
            provider_reference=payment_id,
            provider_event_id=f'late-reconciliation-{payment_id}'[:128],
            captured_amount=amount,
            payment_attempt_id=attempt.pk,
        )
        self.stdout.write(f'Capture reconciled: {result.disposition}.')
