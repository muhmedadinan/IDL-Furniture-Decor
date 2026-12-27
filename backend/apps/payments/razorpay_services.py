"""Idempotent Razorpay order, verification, refund and webhook services."""

import hashlib
import hmac
import json
import re
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.payments.models import (
    PaymentAttempt,
    PaymentEvent,
    PaymentProviderOperation,
    RazorpayWebhookEvent,
    Refund,
)
from apps.checkout.models import CheckoutIntent
from apps.orders.models import Order
from .razorpay_provider import (
    RazorpayAPIError,
    RazorpayClient,
    RazorpayConfigurationError,
    RazorpayTransportError,
    get_razorpay_config,
)
from apps.payments.services import record_verified_online_payment, record_verified_refund_completion

PROVIDER_ID = re.compile(r'^[A-Za-z0-9_]{1,128}$')


class RazorpayConflict(Exception):
    pass


class RazorpayUnavailable(Exception):
    pass


class RazorpayRejected(Exception):
    pass


def to_paise(amount):
    value = Decimal(amount)
    paise = value * 100
    if not value.is_finite() or paise != paise.to_integral_value():
        raise ValidationError({'amount': 'Amount cannot be represented exactly in paise.'})
    return int(paise)


def _fingerprint(path, payload):
    value = json.dumps({'method': 'POST', 'path': path, 'payload': payload}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(value.encode()).hexdigest()


def _order_receipt(order_id, key):
    prefix = f'o{order_id}-'
    return prefix + key.hex[:40 - len(prefix)]


def _set_operation(operation, status, *, reference=None, error='', increment=False, using='default'):
    allowed_transitions = {
        PaymentProviderOperation.Status.PENDING: {
            PaymentProviderOperation.Status.SUBMITTING,
            PaymentProviderOperation.Status.FAILED,
            PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
        },
        PaymentProviderOperation.Status.SUBMITTING: {
            PaymentProviderOperation.Status.SUCCEEDED,
            PaymentProviderOperation.Status.UNKNOWN,
            PaymentProviderOperation.Status.FAILED,
            PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
        },
        PaymentProviderOperation.Status.UNKNOWN: {
            PaymentProviderOperation.Status.SUBMITTING,
            PaymentProviderOperation.Status.SUCCEEDED,
            PaymentProviderOperation.Status.FAILED,
            PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
        },
        PaymentProviderOperation.Status.FAILED: {
            PaymentProviderOperation.Status.SUBMITTING,
            PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
        },
        PaymentProviderOperation.Status.SUCCEEDED: {
            PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
        },
        PaymentProviderOperation.Status.RECONCILIATION_REQUIRED: set(),
    }
    if status != operation.status and status not in allowed_transitions.get(operation.status, set()):
        raise ValidationError({'operation': 'This provider operation transition is not allowed.'})
    operation.status = status
    if reference is not None:
        operation.provider_reference_id = reference
    operation.safe_error_code = error[:64]
    if increment:
        operation.attempt_count += 1
    operation._provider_operation_authorized = True
    try:
        operation.save(using=using, update_fields={
            'status', 'provider_reference_id', 'safe_error_code', 'attempt_count', 'updated_at',
        })
    finally:
        del operation._provider_operation_authorized
    return operation


def _get_or_create_operation(*, kind, attempt=None, refund=None, path, payload, using):
    lookup = {'operation_type': kind}
    lookup['payment_attempt' if attempt is not None else 'refund'] = attempt if attempt is not None else refund
    operation = PaymentProviderOperation.objects.using(using).select_for_update().filter(**lookup).first()
    fingerprint = _fingerprint(path, payload)
    if operation:
        if operation.request_fingerprint != fingerprint:
            raise RazorpayConflict
        return operation
    return PaymentProviderOperation.objects.using(using).create(
        operation_type=kind, payment_attempt=attempt, refund=refund,
        idempotency_key=uuid5(NAMESPACE_URL, f'idl:{kind}:{attempt.pk if attempt else refund.pk}'),
        request_fingerprint=fingerprint,
    )


def create_razorpay_order(*, order_id, customer):
    config = get_razorpay_config()
    client = RazorpayClient(config)
    using = customer._state.db or 'default'
    operation_id = None
    attempt_id = None
    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().filter(
            pk=order_id, customer_id=customer.pk,
        ).first()
        if order is None:
            raise Order.DoesNotExist
        if (order.payment_method != Order.PaymentMethod.RAZORPAY
                or order.status != Order.Status.PENDING_PAYMENT
                or order.payment_status not in {Order.PaymentStatus.PENDING, Order.PaymentStatus.FAILED}
                or not order.items.exists()):
            raise ValidationError({'order': 'This order is not eligible for online payment.'})
        attempt = PaymentAttempt.objects.using(using).select_for_update().filter(
            order=order,
        ).order_by('-attempt_number').first()
        if attempt is None or attempt.status == PaymentAttempt.Status.FAILED:
            last_number = PaymentAttempt.objects.using(using).filter(order=order).order_by(
                '-attempt_number').values_list('attempt_number', flat=True).first() or 0
            attempt = PaymentAttempt.objects.using(using).create(
                order=order, attempt_number=last_number + 1,
                amount=order.payable_total_inclusive, currency=order.currency,
            )
            if order.payment_status == Order.PaymentStatus.FAILED:
                Order._base_manager.using(using).filter(pk=order.pk).update(
                    payment_status=Order.PaymentStatus.PENDING, updated_at=timezone.now(),
                )
        if attempt.status == PaymentAttempt.Status.CAPTURED:
            raise ValidationError({'payment_attempt': 'This payment attempt is already captured.'})
        operation_key = uuid5(NAMESPACE_URL, f'idl:{PaymentProviderOperation.Type.CREATE_ORDER}:{attempt.pk}')
        receipt = _order_receipt(order.pk, operation_key)
        payload = {'amount': to_paise(attempt.amount), 'currency': attempt.currency,
                   'receipt': receipt, 'partial_payment': False}
        operation = _get_or_create_operation(
            kind=PaymentProviderOperation.Type.CREATE_ORDER, attempt=attempt,
            path='/orders', payload=payload, using=using,
        )
        if operation.status == PaymentProviderOperation.Status.SUCCEEDED:
            if attempt.provider_order_id != operation.provider_reference_id:
                _set_operation(operation, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                               error='stored_provider_order_conflict', using=using)
                raise RazorpayConflict
            return {
                'key_id': config.key_id, 'razorpay_order_id': attempt.provider_order_id,
                'amount': payload['amount'], 'currency': order.currency, 'order_id': order.pk,
            }
        if operation.status == PaymentProviderOperation.Status.RECONCILIATION_REQUIRED:
            raise RazorpayConflict
        if operation.status == PaymentProviderOperation.Status.SUBMITTING:
            if (timezone.now() - operation.updated_at).total_seconds() < 30:
                raise RazorpayConflict
            _set_operation(operation, PaymentProviderOperation.Status.UNKNOWN,
                           error='stale_provider_request', using=using)
        action = 'lookup' if operation.status == PaymentProviderOperation.Status.UNKNOWN else 'create'
        _set_operation(operation, PaymentProviderOperation.Status.SUBMITTING,
                       increment=True, using=using)
        operation_id, attempt_id = operation.pk, attempt.pk

    operation = PaymentProviderOperation.objects.get(pk=operation_id)
    attempt = PaymentAttempt.objects.select_related('order').get(pk=attempt_id)
    receipt = _order_receipt(attempt.order_id, operation.idempotency_key)
    try:
        if action == 'lookup':
            response = client.find_order_by_receipt(receipt)
            items = response.get('items', []) if isinstance(response, dict) else []
            matches = [x for x in items if x.get('receipt') == receipt]
            if len(matches) != 1:
                _set_operation_by_id(operation_id, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                                     'provider_order_not_uniquely_recoverable')
                raise RazorpayConflict
            response = matches[0]
        else:
            response = client.create_order(payload['amount'], payload['currency'], receipt)
    except RazorpayTransportError:
        _set_operation_by_id(operation_id, PaymentProviderOperation.Status.UNKNOWN,
                             'provider_order_create_uncertain')
        raise RazorpayUnavailable from None
    except RazorpayAPIError as exc:
        if exc.status_code >= 500 or exc.status_code == 409 or 300 <= exc.status_code < 400:
            _set_operation_by_id(operation_id, PaymentProviderOperation.Status.UNKNOWN,
                                 f'provider_http_{exc.status_code}')
            raise RazorpayUnavailable from None
        _set_operation_by_id(operation_id, PaymentProviderOperation.Status.FAILED,
                             f'provider_http_{exc.status_code}')
        PaymentAttempt.objects.filter(pk=attempt_id).update(status=PaymentAttempt.Status.FAILED)
        raise RazorpayRejected from None

    if (not isinstance(response, dict) or not isinstance(response.get('id'), str)
            or not PROVIDER_ID.fullmatch(response['id'])
            or response.get('amount') != payload['amount']
            or response.get('currency') != payload['currency']
            or response.get('receipt') != receipt):
        _set_operation_by_id(operation_id, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                             'provider_order_response_mismatch', response.get('id') if isinstance(response, dict) else None)
        raise RazorpayConflict

    using = attempt._state.db or 'default'
    conflict = False
    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().get(pk=attempt.order_id)
        locked_attempt = PaymentAttempt._base_manager.using(using).select_for_update().get(pk=attempt_id)
        operation = PaymentProviderOperation._base_manager.using(using).select_for_update().get(pk=operation_id)
        if locked_attempt.provider_order_id not in (None, response['id']):
            _set_operation(operation, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                           reference=response['id'], error='provider_order_collision', using=using)
            conflict = True
        else:
            locked_attempt.provider_order_id = response['id']
            locked_attempt.save(using=using, update_fields={'provider_order_id', 'updated_at'})
            eligible = order.status == Order.Status.PENDING_PAYMENT
            _set_operation(
                operation,
                PaymentProviderOperation.Status.SUCCEEDED if eligible else PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                reference=response['id'], error='' if eligible else 'order_no_longer_eligible', using=using,
            )
            conflict = not eligible
    if conflict:
        raise RazorpayConflict
    return {'key_id': config.key_id, 'razorpay_order_id': response['id'],
            'amount': payload['amount'], 'currency': attempt.currency, 'order_id': attempt.order_id}


def create_razorpay_order_for_intent(*, intent_id, customer):
    """Create/recover the provider order for an active, immutable Checkout Intent."""
    config = get_razorpay_config()
    client = RazorpayClient(config)
    using = customer._state.db or 'default'
    operation_id = attempt_id = None
    with transaction.atomic(using=using):
        intent = CheckoutIntent.objects.using(using).select_for_update().filter(
            pk=intent_id, customer_id=customer.pk,
        ).first()
        if intent is None:
            raise CheckoutIntent.DoesNotExist
        if (intent.status != CheckoutIntent.Status.ACTIVE
                or intent.payment_method != CheckoutIntent.PaymentMethod.RAZORPAY
                or intent.razorpay_amount_inclusive <= 0):
            raise ValidationError({'intent': 'This checkout intent is not eligible for Razorpay payment.'})
        attempt = PaymentAttempt.objects.using(using).select_for_update().filter(
            checkout_intent=intent,
        ).order_by('-attempt_number').first()
        if attempt is None or attempt.status == PaymentAttempt.Status.FAILED:
            last_number = PaymentAttempt.objects.using(using).filter(
                checkout_intent=intent,
            ).order_by('-attempt_number').values_list('attempt_number', flat=True).first() or 0
            attempt = PaymentAttempt.objects.using(using).create(
                checkout_intent=intent,
                attempt_number=last_number + 1,
                amount=intent.razorpay_amount_inclusive,
                currency=intent.currency,
                idempotency_key=uuid5(intent.idempotency_key, f'payment-attempt-{last_number + 1}'),
            )
        if attempt.status == PaymentAttempt.Status.CAPTURED:
            raise ValidationError({'payment_attempt': 'This payment attempt is already captured.'})
        # Each retry receives a distinct provider receipt while repeated
        # requests for the same attempt retain their existing operation key.
        receipt = f'ci{intent.idempotency_key.hex[:30]}a{attempt.attempt_number}'
        payload = {
            'amount': to_paise(attempt.amount), 'currency': attempt.currency,
            'receipt': receipt, 'partial_payment': False,
        }
        operation = _get_or_create_operation(
            kind=PaymentProviderOperation.Type.CREATE_ORDER, attempt=attempt,
            path='/orders', payload=payload, using=using,
        )
        if operation.status == PaymentProviderOperation.Status.SUCCEEDED:
            if attempt.provider_order_id != operation.provider_reference_id:
                _set_operation(operation, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                               error='stored_provider_order_conflict', using=using)
                raise RazorpayConflict
            return {
                'key_id': config.key_id, 'razorpay_order_id': attempt.provider_order_id,
                'amount': payload['amount'], 'currency': attempt.currency,
                'checkout_intent_id': str(intent.pk),
            }
        if operation.status == PaymentProviderOperation.Status.RECONCILIATION_REQUIRED:
            raise RazorpayConflict
        if operation.status == PaymentProviderOperation.Status.SUBMITTING:
            if (timezone.now() - operation.updated_at).total_seconds() < 30:
                raise RazorpayConflict
            _set_operation(operation, PaymentProviderOperation.Status.UNKNOWN,
                           error='stale_provider_request', using=using)
        action = 'lookup' if operation.status == PaymentProviderOperation.Status.UNKNOWN else 'create'
        _set_operation(operation, PaymentProviderOperation.Status.SUBMITTING, increment=True, using=using)
        operation_id, attempt_id = operation.pk, attempt.pk

    operation = PaymentProviderOperation.objects.get(pk=operation_id)
    attempt = PaymentAttempt.objects.select_related('checkout_intent').get(pk=attempt_id)
    try:
        if action == 'lookup':
            response = client.find_order_by_receipt(receipt)
            items = response.get('items', []) if isinstance(response, dict) else []
            matches = [row for row in items if row.get('receipt') == receipt]
            if len(matches) != 1:
                _set_operation_by_id(operation_id, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                                     'provider_order_not_uniquely_recoverable')
                raise RazorpayConflict
            response = matches[0]
        else:
            response = client.create_order(payload['amount'], payload['currency'], receipt)
    except RazorpayTransportError:
        _set_operation_by_id(operation_id, PaymentProviderOperation.Status.UNKNOWN,
                             'provider_order_create_uncertain')
        raise RazorpayUnavailable from None
    except RazorpayAPIError as exc:
        if exc.status_code >= 500 or exc.status_code == 409 or 300 <= exc.status_code < 400:
            _set_operation_by_id(operation_id, PaymentProviderOperation.Status.UNKNOWN,
                                 f'provider_http_{exc.status_code}')
            raise RazorpayUnavailable from None
        _set_operation_by_id(operation_id, PaymentProviderOperation.Status.FAILED,
                             f'provider_http_{exc.status_code}')
        PaymentAttempt.objects.filter(pk=attempt_id).update(status=PaymentAttempt.Status.FAILED)
        raise RazorpayRejected from None
    if (not isinstance(response, dict) or not isinstance(response.get('id'), str)
            or not PROVIDER_ID.fullmatch(response['id'])
            or response.get('amount') != payload['amount']
            or response.get('currency') != payload['currency']
            or response.get('receipt') != receipt):
        _set_operation_by_id(operation_id, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                             'provider_order_response_mismatch', response.get('id') if isinstance(response, dict) else None)
        raise RazorpayConflict
    conflict = False
    with transaction.atomic(using=using):
        intent = CheckoutIntent.objects.using(using).select_for_update().get(pk=attempt.checkout_intent_id)
        locked_attempt = PaymentAttempt.objects.using(using).select_for_update().get(pk=attempt_id)
        operation = PaymentProviderOperation.objects.using(using).select_for_update().get(pk=operation_id)
        if intent.status != CheckoutIntent.Status.ACTIVE or locked_attempt.provider_order_id not in (None, response['id']):
            _set_operation(operation, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                           reference=response['id'], error='intent_or_provider_order_conflict', using=using)
            conflict = True
        else:
            locked_attempt.provider_order_id = response['id']
            locked_attempt.save(using=using, update_fields={'provider_order_id', 'updated_at'})
            _set_operation(operation, PaymentProviderOperation.Status.SUCCEEDED,
                           reference=response['id'], using=using)
    if conflict:
        raise RazorpayConflict
    return {
        'key_id': config.key_id, 'razorpay_order_id': response['id'],
        'amount': payload['amount'], 'currency': attempt.currency,
        'checkout_intent_id': str(attempt.checkout_intent_id),
    }


def verify_razorpay_intent_payment(*, intent_id, customer, provider_order_id, payment_id, signature):
    config = get_razorpay_config()
    if (not all(isinstance(value, str) and value for value in (provider_order_id, payment_id, signature))
            or not PROVIDER_ID.fullmatch(provider_order_id)
            or not PROVIDER_ID.fullmatch(payment_id)
            or not re.fullmatch(r'[0-9a-fA-F]{64}', signature)):
        raise ValidationError({'payment': 'Valid payment verification fields are required.'})
    attempt = PaymentAttempt.objects.select_related('checkout_intent').filter(
        checkout_intent_id=intent_id,
        checkout_intent__customer_id=customer.pk,
        checkout_intent__status__in=[CheckoutIntent.Status.ACTIVE, CheckoutIntent.Status.EXPIRED],
        provider='razorpay', provider_order_id=provider_order_id,
    ).first()
    if attempt is None:
        raise ValidationError({'razorpay_order_id': 'This payment does not belong to the customer checkout intent.'})
    expected = hmac.new(config.key_secret.encode(), f'{provider_order_id}|{payment_id}'.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise ValidationError({'signature': 'Invalid payment signature.'})
    try:
        payment = RazorpayClient(config).fetch_payment(payment_id)
    except (RazorpayTransportError, RazorpayAPIError):
        raise RazorpayUnavailable from None
    if (payment.get('id') != payment_id or payment.get('order_id') != provider_order_id
            or payment.get('status') != 'captured' or payment.get('currency') != attempt.currency
            or type(payment.get('amount')) is not int or payment['amount'] <= 0):
        raise ValidationError({'payment': 'Provider payment status or currency does not match this intent.'})
    from apps.payments.services import record_verified_checkout_intent_capture

    created_at = payment.get('created_at')
    verified_at = datetime.fromtimestamp(created_at, tz=dt_timezone.utc) if type(created_at) is int else timezone.now()
    return record_verified_checkout_intent_capture(
        intent_id=attempt.checkout_intent_id,
        payment_attempt_id=attempt.pk,
        provider_reference=payment_id,
        provider_event_id=f'checkout-{payment_id}'[:128],
        captured_amount=Decimal(payment['amount']) / Decimal(100),
        verified_at=verified_at,
        provider_order_id=payment['order_id'],
        captured_currency=payment['currency'],
    )


def _set_operation_by_id(operation_id, state, error='', reference=None):
    with transaction.atomic():
        operation = PaymentProviderOperation.objects.select_for_update().get(pk=operation_id)
        _set_operation(operation, state, error=error, reference=reference,
                       using=operation._state.db or 'default')


def verify_razorpay_payment(*, order_id, customer, provider_order_id, payment_id, signature):
    config = get_razorpay_config()
    if (not all(isinstance(v, str) and v for v in (provider_order_id, payment_id, signature))
            or not PROVIDER_ID.fullmatch(provider_order_id)
            or not PROVIDER_ID.fullmatch(payment_id)
            or not re.fullmatch(r'[0-9a-fA-F]{64}', signature)):
        raise ValidationError({'payment': 'Valid payment verification fields are required.'})
    attempt = PaymentAttempt.objects.select_related('order').filter(
        order_id=order_id, order__customer_id=customer.pk,
        provider='razorpay', provider_order_id=provider_order_id,
    ).first()
    if attempt is None:
        raise ValidationError({'razorpay_order_id': 'This payment does not belong to the customer order.'})
    expected = hmac.new(config.key_secret.encode(), f'{provider_order_id}|{payment_id}'.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise ValidationError({'signature': 'Invalid payment signature.'})
    try:
        payment = RazorpayClient(config).fetch_payment(payment_id)
    except (RazorpayTransportError, RazorpayAPIError):
        raise RazorpayUnavailable from None
    if (payment.get('id') != payment_id or payment.get('order_id') != provider_order_id
            or payment.get('status') != 'captured' or payment.get('currency') != attempt.currency
            or type(payment.get('amount')) is not int or payment['amount'] <= 0):
        raise ValidationError({'payment': 'Provider payment status or currency does not match this order.'})
    captured_at = payment.get('created_at')
    verified_at = datetime.fromtimestamp(captured_at, tz=dt_timezone.utc) if type(captured_at) is int else timezone.now()
    result = record_verified_online_payment(
        order_id=attempt.order_id, provider_reference=payment_id,
        provider_event_id=f'checkout-{payment_id}'[:128],
        captured_amount=Decimal(payment['amount']) / Decimal(100),
        payment_attempt_id=attempt.pk, verified_at=verified_at,
    )
    if result.disposition == 'refund_required':
        refund_ids = Refund.objects.filter(
            payment_event__provider_capture_id=payment_id,
            status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING),
        ).values_list('id', flat=True)
        for refund_id in refund_ids:
            try:
                submit_razorpay_refund(refund_id=refund_id)
            except (RazorpayConflict, RazorpayRejected, RazorpayUnavailable, RazorpayConfigurationError):
                continue
    return result


def verify_webhook_signature(raw_body, signature):
    config = get_razorpay_config(webhook=True)
    if not isinstance(signature, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', signature):
        return False
    digest = hmac.new(config.webhook_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, signature.lower())


def _normalized_webhook(provider_event_id, raw_body, payload):
    event_type = payload.get('event')
    if not isinstance(event_type, str) or not event_type or len(event_type) > 64:
        raise ValidationError({'event': 'Invalid provider event type.'})
    entities = payload.get('payload') if isinstance(payload.get('payload'), dict) else {}
    payment_wrapper = entities.get('payment')
    refund_wrapper = entities.get('refund')
    payment_entity = payment_wrapper.get('entity') if isinstance(payment_wrapper, dict) else None
    refund_entity = refund_wrapper.get('entity') if isinstance(refund_wrapper, dict) else None
    p = payment_entity if isinstance(payment_entity, dict) else {}
    r = refund_entity if isinstance(refund_entity, dict) else {}

    if event_type.startswith('refund.'):
        entity = r
        provider_payment_id = r.get('payment_id')
    elif event_type.startswith('payment.'):
        entity = p
        provider_payment_id = p.get('id')
    else:
        entity = p or r
        provider_payment_id = (p.get('id') if p else r.get('payment_id'))

    provider_order_id = p.get('order_id') if not event_type.startswith('refund.') else ''
    provider_refund_id = r.get('id')
    provider_receipt = r.get('receipt')
    amount = entity.get('amount')
    currency = entity.get('currency')
    timestamp = payload.get('created_at')
    if type(timestamp) is not int:
        timestamp = entity.get('created_at')
    try:
        occurred_at = datetime.fromtimestamp(timestamp, tz=dt_timezone.utc) if type(timestamp) is int else None
    except (OverflowError, OSError, ValueError):
        occurred_at = None
    return {
        'provider_event_id': provider_event_id,
        'event_type': event_type,
        'provider_payment_id': provider_payment_id if isinstance(provider_payment_id, str) else '',
        'provider_order_id': provider_order_id if isinstance(provider_order_id, str) else '',
        'provider_refund_id': provider_refund_id if isinstance(provider_refund_id, str) else '',
        'provider_receipt': provider_receipt if isinstance(provider_receipt, str) else '',
        'amount_paise': amount if type(amount) is int and amount > 0 else None,
        'currency': currency if isinstance(currency, str) else '',
        'occurred_at': occurred_at,
        'payload_fingerprint': hashlib.sha256(raw_body).hexdigest(),
    }, entity


def receive_razorpay_webhook(*, provider_event_id, raw_body, payload):
    fields, entity = _normalized_webhook(provider_event_id, raw_body, payload)
    using = 'default'
    with transaction.atomic(using=using):
        try:
            with transaction.atomic(using=using):
                event = RazorpayWebhookEvent.objects.using(using).create(**fields)
        except IntegrityError:
            event = RazorpayWebhookEvent.objects.using(using).select_for_update().filter(
                provider_event_id=provider_event_id,
            ).first()
            if event is None:
                raise
            if event.payload_fingerprint != fields['payload_fingerprint']:
                raise ValidationError({'event_id': 'Event identifier conflicts with another payload.'})
            if event.status in {RazorpayWebhookEvent.Status.PROCESSED, RazorpayWebhookEvent.Status.IGNORED,
                                RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED}:
                refunds = []
                if event.event_type == 'payment.captured':
                    refunds = list(Refund.objects.using(using).filter(
                        payment_event__provider_capture_id=event.provider_payment_id,
                        status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING),
                    ).values_list('id', flat=True))
                return {'duplicate': True, 'status': event.status, 'refund_ids': refunds}
        event.processing_attempt_count += 1
        event.save(using=using, update_fields={'processing_attempt_count'})
        result = None
        try:
            with transaction.atomic(using=using):
                result = _process_webhook(event, entity if isinstance(entity, dict) else {})
        except ValidationError:
            # A signed event that conflicts with durable order/capture/refund
            # state requires operator reconciliation, not endless provider
            # retries of a deterministic business conflict.
            event.refresh_from_db(using=using)
            event.status = RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED
            event.safe_error_code = 'business_validation_conflict'
            event.save(using=using, update_fields={'status', 'safe_error_code'})
        except Exception:
            # Roll back partial business work, but retain the inbox row for retries.
            event.refresh_from_db(using=using)
            event.status = RazorpayWebhookEvent.Status.FAILED
            event.safe_error_code = 'business_processing_failed'
            event.save(using=using, update_fields={'status', 'safe_error_code'})
        refund_ids = []
        if result == 'refund_required':
            refund_ids = list(Refund.objects.using(using).filter(
                payment_event__provider_capture_id=event.provider_payment_id,
                status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING),
            ).values_list('id', flat=True))
        return {'duplicate': False, 'status': event.status, 'result': result,
                'refund_ids': refund_ids}


def _finish_webhook(event, status, *, error='', related=None):
    event.status = status
    event.safe_error_code = error[:64]
    if status in {RazorpayWebhookEvent.Status.PROCESSED, RazorpayWebhookEvent.Status.IGNORED}:
        event.processed_at = timezone.now()
    for field, value in (related or {}).items():
        setattr(event, field, value)
    event.save(update_fields={
        'status', 'safe_error_code', 'processed_at', 'order', 'checkout_intent',
        'attempt', 'payment_event', 'refund',
    })


def _record_refund_failure(refund, provider_refund_id):
    using = refund._state.db or 'default'
    with transaction.atomic(using=using):
        order = Order.objects.using(using).select_for_update().get(pk=refund.order_id)
        capture = PaymentEvent.objects.using(using).select_for_update().get(
            pk=refund.payment_event_id, order_id=order.pk,
        )
        locked = Refund.objects.using(using).select_for_update().get(
            pk=refund.pk, order_id=order.pk, payment_event=capture,
        )
        if locked.status == Refund.Status.FAILED:
            if locked.provider_refund_id == provider_refund_id:
                return locked
            raise ValidationError({'provider_refund_id': 'Refund failure conflicts with recorded provider reference.'})
        if locked.status == Refund.Status.SUCCEEDED:
            raise ValidationError({'refund': 'A completed refund cannot be downgraded to failed.'})
        locked.status = Refund.Status.FAILED
        locked.provider_refund_id = provider_refund_id or locked.provider_refund_id
        locked._verified_provider_failure_authorized = True
        locked.save(using=using, update_fields={'status', 'provider_refund_id', 'updated_at'})
        return locked


def _process_webhook(event, entity):
    if event.event_type not in {'payment.captured', 'payment.failed', 'refund.processed', 'refund.failed'}:
        _finish_webhook(event, RazorpayWebhookEvent.Status.IGNORED)
        return None
    if event.event_type.startswith('payment.'):
        attempt = PaymentAttempt.objects.select_related('order', 'checkout_intent').filter(
            provider='razorpay', provider_order_id=event.provider_order_id,
        ).first()
        if attempt is None:
            _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                            error='payment_attempt_not_found')
            return None
        order = attempt.order if attempt.order_id else None
        intent = attempt.checkout_intent if attempt.checkout_intent_id else None
        if order is None and intent is None:
            _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                            error='payment_attempt_has_no_owner', related={'attempt': attempt})
            return None
        related = {'attempt': attempt}
        if order:
            related['order'] = order
        else:
            related['checkout_intent'] = intent
        if (entity.get('id') != event.provider_payment_id
                or entity.get('order_id') != attempt.provider_order_id
                or entity.get('currency') != attempt.currency
                or type(entity.get('amount')) is not int or entity['amount'] <= 0):
            _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                            error='payment_entity_mismatch', related=related)
            return None
        if event.event_type == 'payment.failed':
            if entity.get('status') != 'failed':
                _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                                error='failure_event_status_mismatch',
                                related=related)
                return None
            with transaction.atomic():
                locked_attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
                if order:
                    locked_order = Order.objects.select_for_update().get(pk=order.pk)
                    has_capture = PaymentEvent.objects.filter(order=locked_order).exists()
                else:
                    locked_order = None
                    has_capture = PaymentEvent.objects.filter(checkout_intent=intent).exists()
                if not has_capture and locked_attempt.status != PaymentAttempt.Status.CAPTURED:
                    PaymentAttempt.objects.filter(pk=locked_attempt.pk).update(status=PaymentAttempt.Status.FAILED)
                    if locked_order and locked_order.status == Order.Status.PENDING_PAYMENT:
                        Order.objects.filter(pk=locked_order.pk, payment_status=Order.PaymentStatus.PENDING).update(
                            payment_status=Order.PaymentStatus.FAILED, updated_at=timezone.now(),
                        )
            _finish_webhook(event, RazorpayWebhookEvent.Status.PROCESSED,
                            related=related)
            return None
        if entity.get('status') != 'captured':
            _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                            error='capture_event_not_captured', related=related)
            return None
        capture_at = event.occurred_at or timezone.now()
        existing_capture = PaymentEvent.objects.filter(
            provider='razorpay', provider_capture_id=event.provider_payment_id,
        ).first()
        provider_event_id = existing_capture.provider_event_id if existing_capture else event.provider_event_id
        if order:
            result = record_verified_online_payment(
                order_id=order.pk, provider_reference=event.provider_payment_id,
                provider_event_id=provider_event_id,
                captured_amount=Decimal(event.amount_paise) / Decimal(100),
                payment_attempt_id=attempt.pk, verified_at=capture_at,
            )
            result_order = result.order
            disposition = result.disposition
        else:
            from apps.payments.services import record_verified_checkout_intent_capture

            result_order = record_verified_checkout_intent_capture(
                intent_id=intent.pk,
                payment_attempt_id=attempt.pk,
                provider_reference=event.provider_payment_id,
                provider_event_id=provider_event_id,
                captured_amount=Decimal(event.amount_paise) / Decimal(100),
                verified_at=capture_at,
                provider_order_id=event.provider_order_id,
                captured_currency=event.currency,
            )
            capture_row = PaymentEvent.objects.filter(provider_capture_id=event.provider_payment_id).first()
            disposition = capture_row.processing_status if capture_row else 'reconciliation_required'
        capture = PaymentEvent.objects.filter(provider_capture_id=event.provider_payment_id).first()
        _finish_webhook(event, RazorpayWebhookEvent.Status.PROCESSED,
                        related={**related, 'order': result_order, 'payment_event': capture})
        return disposition

    refund = Refund.objects.select_related('payment_event', 'order').filter(
        provider='razorpay', provider_refund_id=event.provider_refund_id,
    ).first()
    if refund is None and event.provider_refund_id:
        operation = PaymentProviderOperation.objects.select_related('refund').filter(
            operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
            provider_reference_id=event.provider_refund_id,
        ).first()
        refund = operation.refund if operation else None
    if refund is None and event.provider_receipt:
        operation = PaymentProviderOperation.objects.select_related('refund').filter(
            operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
            idempotency_key__hex=event.provider_receipt,
        ).first()
        refund = operation.refund if operation else None
    if refund is None and event.provider_refund_id and type(event.amount_paise) is int:
        # A provider can deliver the signed refund event before the create
        # response was durably associated with its refund ID/receipt. Recover
        # only when capture + amount + currency identify exactly one active
        # refund request; ambiguous matches stay in manual reconciliation.
        capture_ref = PaymentEvent.objects.filter(
            provider='razorpay',
            provider_capture_id=event.provider_payment_id,
        ).values('pk', 'order_id').first()
        if capture_ref:
            order = Order.objects.select_for_update().filter(pk=capture_ref['order_id']).first()
            capture = PaymentEvent.objects.select_for_update().filter(
                pk=capture_ref['pk'], order_id=order.pk if order else None,
            ).first()
            if order and capture:
                candidate_amount = Decimal(event.amount_paise) / Decimal(100)
                candidates = list(Refund.objects.select_for_update().filter(
                    order_id=order.pk,
                    payment_event_id=capture.pk,
                    amount=candidate_amount,
                    currency=event.currency,
                    status__in=(Refund.Status.REQUESTED, Refund.Status.PROCESSING),
                ).order_by('pk')[:2])
                if len(candidates) == 1:
                    refund = candidates[0]
    if refund is None:
        _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                        error='refund_request_not_found')
        return None
    capture = refund.payment_event
    if (event.provider_payment_id != capture.provider_capture_id
            or event.amount_paise != to_paise(refund.amount)
            or event.currency != refund.currency):
        _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                        error='refund_entity_mismatch', related={'order': refund.order, 'refund': refund})
        return None
    if event.event_type == 'refund.processed':
        if entity.get('status') != 'processed':
            _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                            error='refund_processed_status_mismatch',
                            related={'order': refund.order, 'payment_event': capture, 'refund': refund})
            return None
        result = record_verified_refund_completion(
            refund_id=refund.pk, order_id=refund.order_id,
            payment_event_id=capture.pk, provider_refund_id=event.provider_refund_id,
            completed_at=event.occurred_at or timezone.now(),
        )
    else:
        if entity.get('status') != 'failed':
            _finish_webhook(event, RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                            error='refund_failed_status_mismatch',
                            related={'order': refund.order, 'payment_event': capture, 'refund': refund})
            return None
        # A signed terminal failure is audited on the existing Refund record.
        result = _record_refund_failure(refund, event.provider_refund_id)
        op = PaymentProviderOperation.objects.filter(refund=refund).first()
        if op and op.status != PaymentProviderOperation.Status.SUCCEEDED:
            _set_operation_by_id(op.pk, PaymentProviderOperation.Status.FAILED, 'provider_refund_failed')
    _finish_webhook(event, RazorpayWebhookEvent.Status.PROCESSED,
                    related={'order': refund.order, 'payment_event': capture, 'refund': refund})
    return result


def submit_razorpay_refund(*, refund_id):
    config = get_razorpay_config()
    client = RazorpayClient(config)
    using = 'default'
    op_id = None
    fetch_existing = None
    with transaction.atomic(using=using):
        refs = Refund.objects.filter(pk=refund_id).values('order_id', 'payment_event_id').first()
        if refs is None:
            raise Refund.DoesNotExist
        order = Order.objects.select_for_update().get(pk=refs['order_id'])
        capture = PaymentEvent.objects.select_for_update().get(pk=refs['payment_event_id'], order_id=order.pk)
        refund = Refund.objects.select_for_update().get(pk=refund_id, order_id=order.pk)
        if (capture.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED
                or refund.amount <= 0 or refund.amount > capture.amount or refund.currency != 'INR'):
            raise ValidationError({'refund': 'This refund requires manual reconciliation.'})
        if refund.status == Refund.Status.SUCCEEDED:
            return refund
        if refund.status not in {Refund.Status.REQUESTED, Refund.Status.PROCESSING}:
            raise ValidationError({'refund': 'This refund is not eligible for provider submission.'})
        operation_key = uuid5(NAMESPACE_URL, f'idl:{PaymentProviderOperation.Type.CREATE_REFUND}:{refund.pk}')
        receipt = operation_key.hex
        payload = {'amount': to_paise(refund.amount), 'receipt': receipt}
        path = f'/payments/{capture.provider_capture_id}/refund'
        op = _get_or_create_operation(
            kind=PaymentProviderOperation.Type.CREATE_REFUND, refund=refund,
            path=path, payload=payload, using=using,
        )
        if op.status == PaymentProviderOperation.Status.RECONCILIATION_REQUIRED:
            raise RazorpayConflict
        if op.status == PaymentProviderOperation.Status.SUCCEEDED:
            fetch_existing = op.provider_reference_id
        elif op.status == PaymentProviderOperation.Status.SUBMITTING:
            if (timezone.now() - op.updated_at).total_seconds() < 30:
                raise RazorpayConflict
            _set_operation(op, PaymentProviderOperation.Status.UNKNOWN,
                           error='stale_provider_refund_request', using=using)
        if fetch_existing is None:
            _set_operation(op, PaymentProviderOperation.Status.SUBMITTING,
                           increment=True, using=using)
        op_id = op.pk
        payment_id = capture.provider_capture_id
        amount = payload['amount']

    op = PaymentProviderOperation.objects.get(pk=op_id)
    if fetch_existing:
        try:
            provider_refund = client.fetch_refund(fetch_existing)
        except (RazorpayTransportError, RazorpayAPIError):
            raise RazorpayUnavailable from None
    else:
        try:
            provider_refund = client.create_refund(payment_id, amount, receipt, op.idempotency_key.hex)
        except RazorpayTransportError:
            _set_operation_by_id(op_id, PaymentProviderOperation.Status.UNKNOWN, 'provider_refund_uncertain')
            raise RazorpayUnavailable from None
        except RazorpayAPIError as exc:
            state = PaymentProviderOperation.Status.UNKNOWN if (
                exc.status_code >= 500 or exc.status_code == 409
                or 300 <= exc.status_code < 400
            ) else PaymentProviderOperation.Status.FAILED
            _set_operation_by_id(op_id, state, f'provider_http_{exc.status_code}')
            if state == PaymentProviderOperation.Status.UNKNOWN:
                raise RazorpayUnavailable from None
            raise RazorpayRejected from None

    provider_refund_id = provider_refund.get('id') if isinstance(provider_refund, dict) else None
    if (not isinstance(provider_refund_id, str) or not PROVIDER_ID.fullmatch(provider_refund_id)
            or provider_refund.get('payment_id') != payment_id
            or provider_refund.get('amount') != amount
            or provider_refund.get('currency') != 'INR'):
        _set_operation_by_id(op_id, PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
                             'provider_refund_response_mismatch', provider_refund_id)
        raise RazorpayConflict
    with transaction.atomic(using=using):
        order = Order.objects.select_for_update().get(pk=refund.order_id)
        PaymentEvent.objects.select_for_update().get(pk=refund.payment_event_id, order_id=order.pk)
        op = PaymentProviderOperation.objects.select_for_update().get(pk=op_id)
        _set_operation(op, PaymentProviderOperation.Status.SUCCEEDED,
                       reference=provider_refund_id, using=using)
    # The creation/fetch response alone is not interpreted as refund completion.
    if provider_refund.get('status') == 'processed':
        return record_verified_refund_completion(
            refund_id=refund.pk, order_id=refund.order_id,
            payment_event_id=refund.payment_event_id,
            provider_refund_id=provider_refund_id,
        )
    if provider_refund.get('status') == 'failed':
        return _record_refund_failure(refund, provider_refund_id)
    return Refund.objects.get(pk=refund_id)


def reconcile_razorpay_refund(*, refund_id):
    """Verify an existing provider refund and resolve its stored processed event.

    This operation only fetches a refund referenced by a successful create-refund
    operation. It never submits or retries a provider refund.
    """
    config = get_razorpay_config()
    client = RazorpayClient(config)

    snapshot = Refund.objects.select_related('order', 'payment_event').filter(pk=refund_id).first()
    if snapshot is None:
        raise Refund.DoesNotExist
    capture = snapshot.payment_event
    operation = PaymentProviderOperation.objects.filter(
        operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
        refund_id=snapshot.pk,
    ).first()
    if (operation is None or operation.status != PaymentProviderOperation.Status.SUCCEEDED
            or not operation.provider_reference_id
            or not PROVIDER_ID.fullmatch(operation.provider_reference_id)):
        raise RazorpayConflict
    if (capture.provider != 'razorpay' or snapshot.provider != 'razorpay'
            or not PROVIDER_ID.fullmatch(capture.provider_capture_id)
            or snapshot.currency != 'INR' or snapshot.amount <= 0
            or snapshot.amount > capture.amount
            or (snapshot.provider_refund_id
                and snapshot.provider_refund_id != operation.provider_reference_id)
            or snapshot.status == Refund.Status.FAILED):
        raise RazorpayConflict

    matching_events = list(RazorpayWebhookEvent.objects.filter(
        event_type='refund.processed',
        provider_refund_id=operation.provider_reference_id,
        provider_payment_id=capture.provider_capture_id,
        amount_paise=to_paise(snapshot.amount),
        currency=snapshot.currency,
        status__in=(
            RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
            RazorpayWebhookEvent.Status.PROCESSED,
        ),
    ).order_by('pk')[:2])
    if len(matching_events) != 1:
        raise RazorpayConflict
    event_snapshot = matching_events[0]
    if (event_snapshot.order_id not in (None, snapshot.order_id)
            or event_snapshot.payment_event_id not in (None, capture.pk)
            or event_snapshot.refund_id not in (None, snapshot.pk)
            or (capture.attempt_id and event_snapshot.attempt_id not in (None, capture.attempt_id))):
        raise RazorpayConflict

    try:
        provider_refund = client.fetch_refund(operation.provider_reference_id)
    except (RazorpayTransportError, RazorpayAPIError):
        raise RazorpayUnavailable from None

    expected_amount = to_paise(snapshot.amount)
    if (not isinstance(provider_refund, dict)
            or provider_refund.get('id') != operation.provider_reference_id
            or provider_refund.get('payment_id') != capture.provider_capture_id
            or type(provider_refund.get('amount')) is not int
            or provider_refund['amount'] != expected_amount
            or provider_refund.get('currency') != snapshot.currency
            or provider_refund.get('status') != 'processed'):
        raise RazorpayConflict

    using = 'default'
    with transaction.atomic(using=using):
        order = Order.objects.using(using).select_for_update().get(pk=snapshot.order_id)
        locked_capture = PaymentEvent.objects.using(using).select_for_update().get(
            pk=capture.pk, order_id=order.pk,
        )
        refund = Refund.objects.using(using).select_for_update().get(
            pk=snapshot.pk, order_id=order.pk, payment_event_id=locked_capture.pk,
        )
        locked_operation = PaymentProviderOperation.objects.using(using).select_for_update().get(
            pk=operation.pk, refund_id=refund.pk,
            operation_type=PaymentProviderOperation.Type.CREATE_REFUND,
        )
        event = RazorpayWebhookEvent.objects.using(using).select_for_update().get(
            pk=event_snapshot.pk,
        )
        if (locked_operation.status != PaymentProviderOperation.Status.SUCCEEDED
                or locked_operation.provider_reference_id != provider_refund['id']
                or locked_capture.provider_capture_id != provider_refund['payment_id']
                or refund.provider != 'razorpay'
                or refund.currency != provider_refund['currency']
                or to_paise(refund.amount) != provider_refund['amount']
                or refund.amount > locked_capture.amount
                or refund.status not in {
                    Refund.Status.REQUESTED, Refund.Status.PROCESSING,
                    Refund.Status.SUCCEEDED,
                }
                or (refund.provider_refund_id
                    and refund.provider_refund_id != provider_refund['id'])
                or event.event_type != 'refund.processed'
                or event.provider_refund_id != provider_refund['id']
                or event.provider_payment_id != provider_refund['payment_id']
                or event.amount_paise != provider_refund['amount']
                or event.currency != provider_refund['currency']
                or event.status not in {
                    RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
                    RazorpayWebhookEvent.Status.PROCESSED,
                }
                or event.order_id not in (None, order.pk)
                or event.payment_event_id not in (None, locked_capture.pk)
                or event.refund_id not in (None, refund.pk)
                or (locked_capture.attempt_id
                    and event.attempt_id not in (None, locked_capture.attempt_id))):
            raise RazorpayConflict

        completed_refund = record_verified_refund_completion(
            refund_id=refund.pk,
            order_id=order.pk,
            payment_event_id=locked_capture.pk,
            provider_refund_id=provider_refund['id'],
            completed_at=event.occurred_at or timezone.now(),
        )
        event.status = RazorpayWebhookEvent.Status.PROCESSED
        event.safe_error_code = ''
        event.processed_at = event.processed_at or timezone.now()
        event.order = order
        event.attempt_id = locked_capture.attempt_id
        event.payment_event = locked_capture
        event.refund = completed_refund
        event.save(using=using, update_fields={
            'status', 'safe_error_code', 'processed_at',
            'order', 'attempt', 'payment_event', 'refund',
        })

    return completed_refund, event
