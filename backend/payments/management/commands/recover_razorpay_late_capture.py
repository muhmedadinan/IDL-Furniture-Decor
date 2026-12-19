"""Safely record and compensate a captured payment for an expired order."""

import re
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from uuid import UUID, NAMESPACE_URL, uuid5

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from payments.models import (
    PaymentAttempt,
    PaymentEvent,
    RazorpayWebhookEvent,
    Refund,
)
from inventory.models import InventoryReservation
from orders.models import Order, OrderItem
from payments.razorpay_provider import (
    RazorpayAPIError,
    RazorpayClient,
    RazorpayConfigurationError,
    RazorpayTransportError,
    get_razorpay_config,
)
from payments.razorpay_services import (
    RazorpayConflict,
    RazorpayRejected,
    RazorpayUnavailable,
    submit_razorpay_refund,
    to_paise,
)
from payments.services import record_verified_online_payment


PROVIDER_ID = re.compile(r'^[A-Za-z0-9_]{1,128}$')


class Command(BaseCommand):
    help = (
        'Verify a captured Razorpay payment for an expired online order, record it '
        'through the late-capture policy, and submit its refund.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--order-number', required=True, help='IDL public order UUID.')
        parser.add_argument('--payment-id', required=True, help='Razorpay payment identifier.')
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            '--dry-run', action='store_true',
            help='Fetch and validate provider/database state without changing records or submitting a refund.',
        )
        mode.add_argument(
            '--confirm', action='store_true',
            help='Record the verified late capture and submit its refund through the existing service.',
        )

    def handle(self, *args, **options):
        try:
            order_number = UUID(options['order_number'])
        except (ValueError, TypeError, AttributeError):
            raise CommandError('--order-number must be a valid order UUID.') from None

        payment_id = options['payment_id'].strip()
        if not PROVIDER_ID.fullmatch(payment_id):
            raise CommandError('--payment-id must be a valid provider identifier.')

        # No --confirm means dry-run. Mutations and refund submission always
        # require an affirmative flag; explicitly specifying both is rejected
        # by argparse's mutually exclusive group.
        confirmed = options['confirm']
        dry_run = options['dry_run'] or not confirmed

        order = self._get_order(order_number)
        existing_refund = self._already_recovered(order, payment_id)
        if existing_refund is not None:
            self.stdout.write(
                f'Already recorded as a late capture (refund status: {existing_refund.status}); '
                'no provider refund request was repeated.'
            )
            return
        self._validate_order_state(order, payment_id=payment_id, now=timezone.now())

        try:
            provider_payment = RazorpayClient(get_razorpay_config()).fetch_payment(payment_id)
        except (RazorpayConfigurationError, RazorpayAPIError, RazorpayTransportError):
            raise CommandError('Razorpay payment could not be independently verified; no records were changed.') from None

        if not isinstance(provider_payment, dict):
            raise CommandError('Razorpay returned an invalid payment response; no records were changed.')
        if provider_payment.get('id') != payment_id:
            raise CommandError('Razorpay Payment ID did not match; no records were changed.')
        if provider_payment.get('status') != 'captured':
            raise CommandError('Razorpay does not report this payment as captured; no records were changed.')
        if provider_payment.get('currency') != 'INR':
            raise CommandError('Razorpay payment currency is not INR; no records were changed.')
        amount_paise = provider_payment.get('amount')
        if type(amount_paise) is not int or amount_paise <= 0:
            raise CommandError('Razorpay returned an invalid payment amount; no records were changed.')
        captured_at_epoch = provider_payment.get('created_at')
        if type(captured_at_epoch) is not int or captured_at_epoch <= 0:
            raise CommandError('Razorpay returned no valid capture timestamp; no records were changed.')
        try:
            captured_at = datetime.fromtimestamp(captured_at_epoch, tz=dt_timezone.utc)
        except (OverflowError, OSError, ValueError):
            raise CommandError('Razorpay returned an invalid capture timestamp; no records were changed.') from None

        if dry_run:
            # Re-read current state after the provider lookup. This path does
            # not lock rows, call a state-changing service, or submit a refund.
            order = self._get_order(order_number)
            attempt = self._validate_provider_match(order, provider_payment, payment_id)
            self._validate_order_state(order, payment_id=payment_id, now=timezone.now())
            expected_paise = to_paise(order.payable_total_inclusive)
            if amount_paise != expected_paise or amount_paise != to_paise(attempt.amount):
                raise CommandError('Provider amount does not match the order and payment attempt; no records were changed.')
            self.stdout.write(
                'DRY RUN: provider payment and expired-order state verified. '
                'No database records were changed and no refund was submitted.'
            )
            return

        refund, should_submit = self._record_capture(
            order_number=order_number,
            payment_id=payment_id,
            provider_payment=provider_payment,
            amount_paise=amount_paise,
            captured_at=captured_at,
        )
        if not should_submit:
            self.stdout.write(
                f'Already recorded as a late capture (refund status: {refund.status}); '
                'no provider refund request was repeated.'
            )
            return

        try:
            refund = submit_razorpay_refund(refund_id=refund.pk)
        except (RazorpayConfigurationError, RazorpayConflict, RazorpayRejected, RazorpayUnavailable):
            raise CommandError(
                'The verified capture and refund request were recorded, but provider refund '
                'submission did not reach a confirmed outcome. Review the payment operation in Admin.'
            ) from None

        if refund.status == Refund.Status.SUCCEEDED:
            self.stdout.write('Late capture recorded; Razorpay confirmed the refund as completed.')
        elif refund.status == Refund.Status.FAILED:
            raise CommandError(
                'Late capture recorded; Razorpay confirmed the refund failed. Manual reconciliation is required.'
            )
        else:
            self.stdout.write(
                f'Late capture recorded; refund status is {refund.status}. '
                'Provider confirmation is still required.'
            )

    @staticmethod
    def _get_order(order_number):
        order = Order.objects.filter(order_number=order_number).first()
        if order is None:
            raise CommandError('No order was found for that order number.')
        return order

    @staticmethod
    def _already_recovered(order, payment_id):
        """Recognize this command's completed database phase without resubmitting."""
        event_id = f'late-recovery-{payment_id}'
        events = list(PaymentEvent.objects.filter(provider='razorpay', provider_capture_id=payment_id))
        if not events:
            return None
        if len(events) != 1:
            raise CommandError('A conflicting capture record exists; manual reconciliation is required.')
        capture = events[0]
        if (
            capture.order_id != order.pk
            or capture.provider_event_id != event_id
            or capture.processing_status != PaymentEvent.ProcessingStatus.REFUND_PENDING
        ):
            raise CommandError('A conflicting capture record exists; manual reconciliation is required.')
        refunds = list(Refund.objects.filter(payment_event=capture))
        if (
            len(refunds) != 1
            or refunds[0].reason_code != Refund.ReasonCode.LATE_CAPTURE
            or refunds[0].amount != capture.amount
        ):
            raise CommandError('The recorded capture has no matching late-capture refund; manual reconciliation is required.')
        return refunds[0]

    @staticmethod
    def _validate_order_state(order, *, payment_id, now):
        if (
            order.payment_method != Order.PaymentMethod.RAZORPAY
            or order.status != Order.Status.PENDING_PAYMENT
            or order.payment_status != Order.PaymentStatus.PENDING
            or order.payment_verification_reference
        ):
            raise CommandError('Order state is not eligible for late-capture recovery; no records were changed.')

        item_ids = list(OrderItem.objects.filter(order_id=order.pk).values_list('pk', flat=True))
        if not item_ids:
            raise CommandError('Order has no items; manual reconciliation is required.')
        reservations = list(InventoryReservation.objects.filter(order_item_id__in=item_ids))
        if len(reservations) != len(item_ids) or any(
            reservation.status not in {
                InventoryReservation.Status.ACTIVE,
                InventoryReservation.Status.EXPIRED,
            }
            or reservation.expires_at > now
            for reservation in reservations
        ):
            raise CommandError('Order reservations are missing, live, or inconsistent; no records were changed.')
        if PaymentEvent.objects.filter(order_id=order.pk).exists():
            raise CommandError('Order already has a payment event; manual reconciliation is required.')
        if Refund.objects.filter(order_id=order.pk).exists():
            raise CommandError('Order already has a refund record; manual reconciliation is required.')
        if RazorpayWebhookEvent.objects.filter(
            Q(order_id=order.pk) | Q(provider_payment_id=payment_id)
        ).exists():
            raise CommandError('A related webhook record exists; manual reconciliation is required.')

    @staticmethod
    def _validate_provider_match(order, provider_payment, payment_id):
        provider_order_id = provider_payment.get('order_id')
        if not isinstance(provider_order_id, str) or not PROVIDER_ID.fullmatch(provider_order_id):
            raise CommandError('Razorpay returned an invalid provider order reference; no records were changed.')
        attempts = list(PaymentAttempt.objects.filter(
            order_id=order.pk,
            provider='razorpay',
            provider_order_id=provider_order_id,
        ))
        if len(attempts) != 1:
            raise CommandError('Payment does not match exactly one order attempt; manual reconciliation is required.')
        attempt = attempts[0]
        if attempt.status != PaymentAttempt.Status.PENDING:
            raise CommandError('Payment attempt is not pending; manual reconciliation is required.')
        if attempt.currency != 'INR' or attempt.amount != order.payable_total_inclusive:
            raise CommandError('Stored order and payment-attempt amounts or currency conflict; no records were changed.')
        if provider_payment.get('id') != payment_id:
            raise CommandError('Razorpay Payment ID did not match; no records were changed.')
        return attempt

    def _record_capture(self, *, order_number, payment_id, provider_payment, amount_paise, captured_at):
        event_id = f'late-recovery-{payment_id}'
        if len(event_id) > 128:
            raise CommandError('Payment identifier is too long for safe recovery.')
        stable_key = uuid5(NAMESPACE_URL, f'idl:late-capture-recovery:{order_number}:{payment_id}')
        try:
            with transaction.atomic():
                order = Order.objects.select_for_update().get(order_number=order_number)
                now = timezone.now()
                existing = self._already_recovered(order, payment_id)
                if existing is not None:
                    return existing, False
                self._validate_order_state(order, payment_id=payment_id, now=now)
                attempt = self._validate_provider_match(order, provider_payment, payment_id)
                expected_paise = to_paise(order.payable_total_inclusive)
                if amount_paise != expected_paise or amount_paise != to_paise(attempt.amount):
                    raise CommandError('Provider amount does not match the order and attempt; no records were changed.')
                if RazorpayWebhookEvent.objects.filter(
                    Q(order_id=order.pk)
                    | Q(provider_order_id=attempt.provider_order_id)
                    | Q(provider_payment_id=payment_id)
                ).exists():
                    raise CommandError('A related webhook record exists; manual reconciliation is required.')
                if PaymentEvent.objects.filter(
                    Q(provider='razorpay', provider_capture_id=payment_id)
                    | Q(provider='razorpay', provider_event_id=event_id)
                ).exists():
                    raise CommandError('A conflicting capture record exists; manual reconciliation is required.')

                result = record_verified_online_payment(
                    order_id=order.pk,
                    provider_reference=payment_id,
                    provider_event_id=event_id,
                    captured_amount=Decimal(amount_paise) / Decimal(100),
                    payment_attempt_id=attempt.pk,
                    verified_at=captured_at,
                    idempotency_key=stable_key,
                )
                if result.disposition != 'refund_required':
                    raise CommandError('Capture did not follow the late-capture refund path; transaction was rolled back.')
                capture = PaymentEvent.objects.get(
                    order_id=order.pk,
                    provider_capture_id=payment_id,
                    provider_event_id=event_id,
                    processing_status=PaymentEvent.ProcessingStatus.REFUND_PENDING,
                )
                refunds = list(Refund.objects.filter(payment_event=capture))
                if (
                    len(refunds) != 1
                    or refunds[0].status != Refund.Status.REQUESTED
                    or refunds[0].reason_code != Refund.ReasonCode.LATE_CAPTURE
                    or refunds[0].amount != capture.amount
                ):
                    raise CommandError('Late-capture refund request was not created as expected; transaction was rolled back.')
                return refunds[0], True
        except Order.DoesNotExist:
            raise CommandError('Order state changed during verification; no recovery was recorded.') from None
