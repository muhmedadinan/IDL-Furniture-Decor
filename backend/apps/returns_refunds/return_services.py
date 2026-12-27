from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_EVEN
from uuid import uuid5
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.inventory.services import restore_return_item_inventory_locked
from apps.orders.models import Order
from apps.returns_refunds.models import (
    COMPANY_FAULT_RETURN_REASONS,
    RETURN_REASON_CHOICES,
    ReturnRequest,
    ReturnRequestItem,
)
from apps.wallet.models import WalletTransaction
from apps.wallet.services import credit_wallet


IST = ZoneInfo('Asia/Kolkata')
CENT = Decimal('0.01')
ZERO = Decimal('0.00')
VALID_REASON_VALUES = {value for value, _ in RETURN_REASON_CHOICES}


class ReturnRequestConflictError(ValidationError):
    """Raised on duplicate submissions or conflicting idempotent retries (HTTP 409)."""


def _money(value):
    return Decimal(str(value or '0.00')).quantize(CENT, rounding=ROUND_HALF_EVEN)


def get_return_deadline(delivered_at):
    """Return end-of-day (23:59:59.999999) on Day 7 in Asia/Kolkata (delivery date = Day 0)."""
    if delivered_at is None:
        return None
    delivery_date = timezone.localtime(delivered_at, IST).date()
    deadline_date = delivery_date + timedelta(days=7)
    return datetime.combine(deadline_date, time(23, 59, 59, 999999), tzinfo=IST)


def _allocate_coupon_shares(order_items, coupon_discount):
    coupon_discount = _money(coupon_discount)
    if coupon_discount <= ZERO or not order_items:
        return {}
    line_totals = [_money(item.line_total_inclusive) for item in order_items]
    positive_indices = [idx for idx, total in enumerate(line_totals) if total > ZERO]
    if not positive_indices:
        return {item.pk: ZERO for item in order_items}
    subtotal = sum((line_totals[idx] for idx in positive_indices), ZERO)
    if subtotal <= ZERO:
        return {item.pk: ZERO for item in order_items}

    remainder_idx = positive_indices[-1]
    shares = {}
    allocated = ZERO
    for index, (item, line_total) in enumerate(zip(order_items, line_totals)):
        if line_total <= ZERO:
            shares[item.pk] = ZERO
            continue
        if index == remainder_idx:
            share = min(max(coupon_discount - allocated, ZERO), line_total).quantize(
                CENT, rounding=ROUND_HALF_EVEN,
            )
        else:
            share = (coupon_discount * line_total / subtotal).quantize(
                CENT, rounding=ROUND_HALF_EVEN,
            )
            share = min(max(share, ZERO), line_total)
            allocated += share
        shares[item.pk] = share
    return shares


def _resolve_saleable_decision(decision, accepted):
    """Resolve and validate saleable_quantity and is_saleable without silent overwrites."""
    raw_qty = decision.get('saleable_quantity')
    raw_flag = decision.get('is_saleable')
    if raw_qty is not None and raw_flag is not None:
        qty = int(raw_qty)
        if bool(raw_flag) and qty == 0:
            raise ValidationError({
                'items': 'saleable_quantity cannot be 0 when is_saleable is true.'
            })
        if not bool(raw_flag) and qty > 0:
            raise ValidationError({
                'items': 'is_saleable cannot be false when saleable_quantity is greater than 0.'
            })
    if raw_qty is None:
        saleable_qty = accepted if bool(raw_flag) else 0
    else:
        saleable_qty = int(raw_qty)
    if saleable_qty < 0 or saleable_qty > accepted:
        raise ValidationError({
            'items': 'Saleable quantity cannot exceed accepted quantity.'
        })
    return saleable_qty, saleable_qty > 0


def _resolve_company_fault(r_item, decision):
    """Resolve whether an item qualifies as company/courier fault for shipping refund."""
    explicit = decision.get('company_fault')
    if r_item.reason in COMPANY_FAULT_RETURN_REASONS:
        if explicit is False:
            raise ValidationError({
                'items': f'{r_item.reason} is already classified as a company-fault return reason.'
            })
        return True
    if r_item.reason == 'Other':
        return bool(explicit)
    if explicit is True:
        raise ValidationError({
            'items': 'Customer preference returns cannot be classified as company fault.'
        })
    return False


def get_order_return_eligibility(order, *, now=None, existing_request=None):
    """Evaluate delivered-order return eligibility under the 7-day policy."""
    if existing_request is None:
        existing_request = getattr(order, 'return_request', None)

    deadline = get_return_deadline(order.delivered_at) if order.delivered_at else None
    deadline_iso = deadline.isoformat() if deadline else None

    if existing_request is not None:
        return {
            'eligible': False,
            'reason': 'A return request has already been submitted for this order.',
            'deadline_at': deadline_iso,
        }
    if order.status != Order.Status.DELIVERED:
        return {
            'eligible': False,
            'reason': 'Only delivered orders are eligible for return.',
            'deadline_at': deadline_iso,
        }
    if order.payment_method == Order.PaymentMethod.COD and order.payment_status != Order.PaymentStatus.PAID:
        return {
            'eligible': False,
            'reason': 'Uncollected COD orders are not eligible for a return refund.',
            'deadline_at': deadline_iso,
        }
    if order.payment_method == Order.PaymentMethod.RAZORPAY and order.payment_status != Order.PaymentStatus.PAID:
        return {
            'eligible': False,
            'reason': 'Only paid online orders are eligible for a return refund.',
            'deadline_at': deadline_iso,
        }
    if order.payment_method == Order.PaymentMethod.WALLET and order.payment_status != Order.PaymentStatus.PAID:
        return {
            'eligible': False,
            'reason': 'Only paid orders are eligible for a return refund.',
            'deadline_at': deadline_iso,
        }
    if deadline is None:
        return {
            'eligible': False,
            'reason': 'Delivery date is unavailable for this order.',
            'deadline_at': None,
        }
    current_time = now or timezone.now()
    if timezone.localtime(current_time, IST) > deadline:
        return {
            'eligible': False,
            'reason': 'The 7-day return window has expired.',
            'deadline_at': deadline_iso,
        }
    return {
        'eligible': True,
        'reason': '',
        'deadline_at': deadline_iso,
    }


def create_return_request(*, order_id, customer, items, idempotency_key, using='default'):
    """Submit one customer return request without touching wallet or inventory."""
    if not items:
        raise ValidationError({'items': 'Select at least one item to return.'})

    with transaction.atomic(using=using):
        order = (
            Order._base_manager.using(using)
            .select_for_update()
            .filter(pk=order_id, customer=customer)
            .first()
        )
        if order is None:
            return None

        user_model = Order._meta.get_field('customer').remote_field.model
        customer_state = (
            user_model._base_manager.using(using)
            .filter(pk=customer.pk)
            .values('role', 'is_active', 'is_blocked')
            .first()
        )
        if (
            customer_state is None
            or customer_state['role'] != 'customer'
            or not customer_state['is_active']
            or customer_state['is_blocked']
        ):
            raise ValidationError({'customer': 'Only an active, unblocked customer may submit a return request.'})

        existing = (
            ReturnRequest.objects.using(using)
            .select_for_update()
            .prefetch_related('items__order_item')
            .filter(order=order)
            .first()
        )
        if existing is not None:
            if existing.idempotency_key == idempotency_key and existing.customer_id == customer.pk:
                existing_signature = sorted(
                    (row.order_item_id, row.requested_quantity, row.reason, (row.explanation or '').strip())
                    for row in existing.items.all()
                )
                submitted_signature = sorted(
                    (int(raw['order_item_id']), int(raw['quantity']), raw['reason'], (raw.get('explanation') or '').strip())
                    for raw in items
                )
                if existing_signature != submitted_signature:
                    raise ReturnRequestConflictError({
                        'idempotency_key': 'This idempotency key was already used with different return items.'
                    })
                existing._idempotent_replay = True
                return existing
            raise ReturnRequestConflictError({'return_request': 'A return request already exists for this order.'})

        eligibility = get_order_return_eligibility(order, existing_request=None)
        if not eligibility['eligible']:
            raise ValidationError({'order': eligibility['reason']})

        order_items = {
            item.pk: item
            for item in order.items.select_for_update().order_by('pk')
        }
        seen_ids = set()
        validated_rows = []
        for raw in items:
            order_item_id = raw['order_item_id']
            quantity = raw['quantity']
            reason = raw['reason']
            explanation = (raw.get('explanation') or '').strip()

            if order_item_id in seen_ids:
                raise ValidationError({'items': 'Each order item may appear only once per return request.'})
            seen_ids.add(order_item_id)

            order_item = order_items.get(order_item_id)
            if order_item is None:
                raise ValidationError({'items': 'Selected order item does not belong to this order.'})
            if quantity < 1 or quantity > order_item.quantity:
                raise ValidationError({
                    'items': f'Return quantity for {order_item.product_name_snapshot} must be between 1 and {order_item.quantity}.'
                })
            if reason not in VALID_REASON_VALUES:
                raise ValidationError({'items': 'Select a valid return reason.'})
            if reason == 'Other' and not explanation:
                raise ValidationError({'items': 'Provide an explanation when selecting Other.'})

            validated_rows.append((order_item, quantity, reason, explanation))

        try:
            return_request = ReturnRequest(
                order=order,
                customer=customer,
                status=ReturnRequest.Status.PENDING_REVIEW,
                currency=order.currency,
                idempotency_key=idempotency_key,
            )
            return_request._return_service_authorized = True
            try:
                return_request.save(using=using)
            finally:
                del return_request._return_service_authorized

            for order_item, quantity, reason, explanation in validated_rows:
                item_obj = ReturnRequestItem(
                    return_request=return_request,
                    order_item=order_item,
                    requested_quantity=quantity,
                    reason=reason,
                    explanation=explanation,
                )
                item_obj._return_service_authorized = True
                try:
                    item_obj.save(using=using)
                finally:
                    del item_obj._return_service_authorized
        except IntegrityError as exc:
            raise ReturnRequestConflictError({
                'return_request': 'A return request already exists for this order.'
            }) from exc

        loaded = (
            ReturnRequest.objects.using(using)
            .select_related('order', 'customer', 'decided_by')
            .prefetch_related('items__order_item')
            .get(pk=return_request.pk)
        )
        loaded._idempotent_replay = False
        return loaded


def approve_return_request(*, return_id, actor, item_decisions, inspection_notes='', using='default'):
    """Approve inspected return quantities, credit Wallet once, and restore saleable stock."""
    if actor is None:
        raise ValidationError({'actor': 'An authorized Admin is required.'})

    notes = (inspection_notes or '').strip()
    ref = ReturnRequest.objects.using(using).filter(pk=return_id).values('order_id').first()
    if ref is None:
        return None

    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().get(pk=ref['order_id'])
        return_request = (
            ReturnRequest.objects.using(using)
            .select_for_update()
            .get(pk=return_id, order_id=order.pk)
        )
        user_model = Order._meta.get_field('customer').remote_field.model
        locked_actor = user_model._base_manager.using(using).select_for_update().get(pk=actor.pk)
        if locked_actor.role != 'admin' or not locked_actor.is_active or locked_actor.is_blocked:
            raise ValidationError({'actor': 'Only an active, unblocked Admin may approve returns.'})

        if return_request.status == ReturnRequest.Status.APPROVED:
            if return_request.inspection_notes != notes:
                raise ReturnRequestConflictError({
                    'inspection_notes': 'This return request was already approved with different inspection notes.'
                })
            existing_items = list(
                ReturnRequestItem.objects.using(using)
                .filter(return_request=return_request)
                .order_by('id')
            )
            seen_retry_ids = set()
            retry_by_id = {}
            for d in item_decisions:
                if d['item_id'] in seen_retry_ids:
                    raise ValidationError({'items': 'Duplicate item_id entries are not allowed.'})
                seen_retry_ids.add(d['item_id'])
                retry_by_id[d['item_id']] = d
            if set(retry_by_id) != {item.pk for item in existing_items}:
                raise ReturnRequestConflictError({
                    'return_request': 'This return request was already approved with different item decisions.'
                })
            for item in existing_items:
                decision = retry_by_id[item.pk]
                accepted = int(decision['accepted_quantity'])
                rejected = int(decision['rejected_quantity'])
                saleable_qty, is_saleable_bool = _resolve_saleable_decision(decision, accepted)
                item_company_fault = _resolve_company_fault(item, decision) if accepted > 0 else False
                if (
                    accepted != item.accepted_quantity
                    or rejected != item.rejected_quantity
                    or saleable_qty != item.saleable_quantity
                    or is_saleable_bool != item.is_saleable
                    or item_company_fault != item.company_fault
                ):
                    raise ReturnRequestConflictError({
                        'return_request': 'This return request was already approved with different quantities or classifications.'
                    })
            return (
                ReturnRequest.objects.using(using)
                .select_related('order', 'customer', 'decided_by')
                .prefetch_related('items__order_item')
                .get(pk=return_request.pk)
            )
        if return_request.status != ReturnRequest.Status.PENDING_REVIEW:
            raise ReturnRequestConflictError({'return_request': 'Only pending return requests can be approved.'})

        if order.status != Order.Status.DELIVERED:
            raise ValidationError({'order': 'Only delivered orders can have return requests approved.'})
        if order.payment_status != Order.PaymentStatus.PAID:
            raise ValidationError({'order': 'Only paid orders are eligible for a return wallet refund.'})

        return_items = list(
            ReturnRequestItem.objects.using(using)
            .select_for_update()
            .select_related('order_item')
            .filter(return_request=return_request)
            .order_by('id')
        )
        decisions_by_item_id = {}
        for d in item_decisions:
            if d['item_id'] in decisions_by_item_id:
                raise ValidationError({'items': 'Duplicate item_id entries are not allowed.'})
            decisions_by_item_id[d['item_id']] = d
        if set(decisions_by_item_id) != {item.pk for item in return_items}:
            raise ValidationError({'items': 'Provide an inspection decision for every requested item.'})

        order_items = list(order.items.order_by('id'))
        coupon_shares = _allocate_coupon_shares(order_items, order.coupon_discount_inclusive)

        product_refund_total = ZERO
        company_fault_accepted = False
        pending_updates = []

        for r_item in return_items:
            decision = decisions_by_item_id[r_item.pk]
            accepted = int(decision['accepted_quantity'])
            rejected = int(decision['rejected_quantity'])

            if accepted < 0 or rejected < 0 or accepted + rejected != r_item.requested_quantity:
                raise ValidationError({
                    'items': f'Accepted + rejected quantity must equal requested quantity ({r_item.requested_quantity}).'
                })
            saleable_qty, is_saleable = _resolve_saleable_decision(decision, accepted)
            item_company_fault = _resolve_company_fault(r_item, decision) if accepted > 0 else False

            oi = r_item.order_item
            item_coupon_share = coupon_shares.get(oi.pk, ZERO)
            net_line_total = max(_money(oi.line_total_inclusive) - item_coupon_share, ZERO)
            item_refund = (
                (net_line_total * Decimal(accepted) / Decimal(oi.quantity)).quantize(
                    CENT, rounding=ROUND_HALF_EVEN,
                )
                if accepted > 0 and oi.quantity > 0
                else ZERO
            )
            product_refund_total += item_refund
            if accepted > 0 and item_company_fault:
                company_fault_accepted = True

            pending_updates.append(
                (r_item, accepted, rejected, saleable_qty, is_saleable, item_company_fault, item_refund)
            )

        if all(accepted == 0 for _, accepted, *_ in pending_updates):
            raise ValidationError({
                'items': 'At least one unit must be accepted to approve. Use Reject when rejecting all items.'
            })

        # Shipping refund strictly follows CODEX-README.md Section 12.4:
        # full original shipping only for company/courier fault; never from current settings.
        shipping_refund = (
            _money(order.shipping_amount_inclusive) if company_fault_accepted else ZERO
        )
        max_refundable = (_money(order.wallet_amount_inclusive) + _money(order.payable_total_inclusive)).quantize(
            CENT, rounding=ROUND_HALF_EVEN,
        )
        total_refund = min(product_refund_total + shipping_refund, max_refundable).quantize(
            CENT, rounding=ROUND_HALF_EVEN,
        )
        if total_refund < product_refund_total:
            product_refund_total = total_refund
            shipping_refund = ZERO
        else:
            shipping_refund = (total_refund - product_refund_total).quantize(
                CENT, rounding=ROUND_HALF_EVEN,
            )

        # Restore ONLY accepted saleable quantities, locked strictly in ascending
        # product_id order (matching _lock_order_products) to prevent deadlocks.
        pending_updates_by_product = sorted(
            pending_updates,
            key=lambda entry: (entry[0].order_item.product_id, entry[0].pk),
        )
        for r_item, accepted, rejected, saleable_qty, is_saleable, item_company_fault, item_refund in pending_updates_by_product:
            restored = r_item.inventory_restored
            if saleable_qty > 0 and not restored:
                movement = restore_return_item_inventory_locked(
                    order_item=r_item.order_item,
                    quantity=saleable_qty,
                    actor=locked_actor,
                    reason=f'Approved return #{return_request.pk} (saleable units restored).',
                    idempotency_key=uuid5(return_request.idempotency_key, f'return-restore-{r_item.pk}'),
                    using=using,
                )
                restored = movement is not None

            r_item.accepted_quantity = accepted
            r_item.rejected_quantity = rejected
            r_item.saleable_quantity = saleable_qty
            r_item.is_saleable = is_saleable
            r_item.company_fault = item_company_fault
            r_item.inventory_restored = restored
            r_item.refund_amount = item_refund
            r_item._decision_authorized = True
            try:
                r_item.save(using=using, update_fields=[
                    'accepted_quantity', 'rejected_quantity', 'saleable_quantity',
                    'is_saleable', 'company_fault', 'inventory_restored', 'refund_amount',
                ])
            finally:
                del r_item._decision_authorized

        wallet_txn_id = return_request.wallet_transaction_id
        wallet_credited = return_request.wallet_credited
        if total_refund > ZERO and not wallet_credited:
            customer_user = user_model._base_manager.using(using).get(pk=return_request.customer_id)
            txn = credit_wallet(
                customer=customer_user,
                amount=total_refund,
                reason=WalletTransaction.Reason.ADMIN_APPROVED_REFUND,
                idempotency_key=uuid5(return_request.idempotency_key, 'return-wallet-refund'),
                reference_type='return_request',
                reference_id=str(return_request.pk),
                using=using,
            )
            wallet_credited = True
            wallet_txn_id = txn.pk

            # Update order payment_status only after successful wallet credit,
            # keeping order.status == DELIVERED and preserving all snapshots.
            new_payment_status = (
                Order.PaymentStatus.REFUNDED
                if total_refund >= max_refundable
                else Order.PaymentStatus.PARTIALLY_REFUNDED
            )
            Order._base_manager.using(using).filter(pk=order.pk).update(
                payment_status=new_payment_status,
                updated_at=timezone.now(),
            )

        return_request.status = ReturnRequest.Status.APPROVED
        return_request.product_refund_amount = product_refund_total
        return_request.shipping_refund_amount = shipping_refund
        return_request.refund_amount = total_refund
        return_request.wallet_credited = wallet_credited
        return_request.wallet_transaction_id = wallet_txn_id
        return_request.inspection_notes = notes
        return_request.decided_at = timezone.now()
        return_request.decided_by = locked_actor
        return_request.rejection_reason = ''
        return_request._decision_authorized = True
        try:
            return_request.save(using=using, update_fields=[
                'status', 'product_refund_amount', 'shipping_refund_amount',
                'refund_amount', 'wallet_credited', 'wallet_transaction_id',
                'inspection_notes', 'decided_at', 'decided_by', 'rejection_reason',
            ])
        finally:
            del return_request._decision_authorized

        return (
            ReturnRequest.objects.using(using)
            .select_related('order', 'customer', 'decided_by')
            .prefetch_related('items__order_item')
            .get(pk=return_request.pk)
        )


def reject_return_request(*, return_id, actor, rejection_reason, inspection_notes='', using='default'):
    """Reject a pending return request with mandatory reason; no wallet or stock changes."""
    reason = (rejection_reason or '').strip()
    notes = (inspection_notes or '').strip()
    if not reason:
        raise ValidationError({'rejection_reason': 'A rejection reason is required.'})
    if actor is None:
        raise ValidationError({'actor': 'An authorized Admin is required.'})

    ref = ReturnRequest.objects.using(using).filter(pk=return_id).values('order_id').first()
    if ref is None:
        return None

    with transaction.atomic(using=using):
        order = Order._base_manager.using(using).select_for_update().get(pk=ref['order_id'])
        return_request = (
            ReturnRequest.objects.using(using)
            .select_for_update()
            .get(pk=return_id, order_id=order.pk)
        )
        user_model = Order._meta.get_field('customer').remote_field.model
        locked_actor = user_model._base_manager.using(using).select_for_update().get(pk=actor.pk)
        if locked_actor.role != 'admin' or not locked_actor.is_active or locked_actor.is_blocked:
            raise ValidationError({'actor': 'Only an active, unblocked Admin may reject returns.'})

        if return_request.status == ReturnRequest.Status.REJECTED:
            if return_request.rejection_reason != reason or return_request.inspection_notes != notes:
                raise ReturnRequestConflictError({
                    'return_request': 'This return request already has a different rejection decision.'
                })
            return (
                ReturnRequest.objects.using(using)
                .select_related('order', 'customer', 'decided_by')
                .prefetch_related('items__order_item')
                .get(pk=return_request.pk)
            )
        if return_request.status != ReturnRequest.Status.PENDING_REVIEW:
            raise ReturnRequestConflictError({'return_request': 'Only pending return requests can be rejected.'})

        for r_item in ReturnRequestItem.objects.using(using).select_for_update().filter(return_request=return_request):
            r_item.accepted_quantity = 0
            r_item.rejected_quantity = r_item.requested_quantity
            r_item.saleable_quantity = 0
            r_item.is_saleable = False
            r_item.company_fault = False
            r_item.refund_amount = ZERO
            r_item._decision_authorized = True
            try:
                r_item.save(using=using, update_fields=[
                    'accepted_quantity', 'rejected_quantity', 'saleable_quantity',
                    'is_saleable', 'company_fault', 'refund_amount',
                ])
            finally:
                del r_item._decision_authorized

        return_request.status = ReturnRequest.Status.REJECTED
        return_request.product_refund_amount = ZERO
        return_request.shipping_refund_amount = ZERO
        return_request.refund_amount = ZERO
        return_request.wallet_credited = False
        return_request.inspection_notes = notes
        return_request.rejection_reason = reason
        return_request.decided_at = timezone.now()
        return_request.decided_by = locked_actor
        return_request._decision_authorized = True
        try:
            return_request.save(using=using, update_fields=[
                'status', 'product_refund_amount', 'shipping_refund_amount',
                'refund_amount', 'wallet_credited', 'inspection_notes',
                'rejection_reason', 'decided_at', 'decided_by',
            ])
        finally:
            del return_request._decision_authorized

        return (
            ReturnRequest.objects.using(using)
            .select_related('order', 'customer', 'decided_by')
            .prefetch_related('items__order_item')
            .get(pk=return_request.pk)
        )
