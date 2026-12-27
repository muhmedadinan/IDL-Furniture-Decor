"""Order creation and customer refund-request services."""

from decimal import Decimal
from uuid import NAMESPACE_URL, uuid4, uuid5

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.addresses.models import Address
from apps.payments.models import PaymentAttempt, PaymentEvent, PaymentProviderOperation, Refund
from apps.orders.models import CommerceConfiguration, Order
from common.constants import MAX_CART_ITEM_QUANTITY
from common.money import CENT, _money


class CommerceConfigurationUnavailable(Exception):
    """Raised when the required singleton shipping configuration is missing."""


def get_order_shipping_amount_inclusive(*, using='default', lock=False):
    """Read the persisted GST-inclusive shipping amount, optionally with a row lock."""
    configuration = CommerceConfiguration.objects.using(using)
    if lock:
        configuration = configuration.select_for_update()
    try:
        return configuration.get(
            pk=CommerceConfiguration.SINGLETON_PK,
        ).shipping_amount_inclusive
    except CommerceConfiguration.DoesNotExist as exc:
        raise CommerceConfigurationUnavailable from exc


def _validate_quantity(product, quantity):
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        raise ValidationError({'quantity': 'Quantity must be a positive integer.'})
    if quantity > min(MAX_CART_ITEM_QUANTITY, product.maximum_quantity_per_customer):
        raise ValidationError({
            'quantity': f'Quantity cannot exceed this product limit of {min(MAX_CART_ITEM_QUANTITY, product.maximum_quantity_per_customer)} per order.'
        })
    if quantity > product.available_stock:
        raise ValidationError({'quantity': f'Only {product.available_stock} unit(s) are currently available.'})


def _snapshots(customer, address):
    if address.user_id != customer.pk:
        raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
    return {
        'customer_name_snapshot': address.full_name,
        'customer_mobile_snapshot': address.phone_number,
        'delivery_address_line_1_snapshot': address.address_line_1,
        'delivery_address_line_2_snapshot': address.address_line_2,
        'delivery_city_snapshot': address.city,
        'delivery_state_snapshot': address.state,
        'delivery_postal_code_snapshot': address.postal_code,
        'delivery_country_snapshot': address.country,
    }


class CancellationRefundConflict(ValidationError):
    """The customer can retry cancellation after provider reconciliation."""


def _create_order(*, customer, address, payment_method, shipping_amount_inclusive,
                  requested_items, cart=None, using, coupon_code=None,
                  wallet_amount_inclusive=Decimal('0.00'), idempotency_key=None,
                  checkout_idempotency_key=None, checkout_request_fingerprint=None):
    from apps.inventory.models import InventoryMovement
    from apps.inventory.services import _lock_products, _movement
    from apps.orders.models import OrderItem, OrderStatusHistory
    from apps.orders.constants import MAX_COD_ORDER_TOTAL
    from apps.products.pricing import calculate_product_price

    shipping = _money(shipping_amount_inclusive, 'shipping_amount_inclusive')
    if payment_method != Order.PaymentMethod.COD:
        raise ValidationError({'payment_method': 'Online payment requires a Checkout Intent.'})
    if not requested_items:
        raise ValidationError({'items': 'An order cannot be created without cart items.'})

    product_by_id = _lock_products(
        [row['product_id'] for row in requested_items], using=using,
    )
    quantities = {}
    for row in requested_items:
        product_id = row['product_id']
        if product_id in quantities:
            raise ValidationError({'items': 'A product may appear only once in an order.'})
        quantity = row['quantity']
        product = product_by_id[product_id]
        _validate_quantity(product, quantity)
        quantities[product_id] = quantity

    from apps.offers.services import resolve_product_unit_pricing

    prices_by_id = resolve_product_unit_pricing(
        [product_by_id[product_id] for product_id in quantities],
        using=using,
    )
    subtotal = sum(
        (prices_by_id[product_id].final_unit_price * quantity
         for product_id, quantity in quantities.items()),
        Decimal('0.00'),
    ).quantize(CENT)
    from apps.coupons.services import calculate_coupon_discount

    coupon_discount = calculate_coupon_discount(
        code=coupon_code, discounted_product_subtotal=subtotal, using=using,
    )
    wallet_amount = _money(wallet_amount_inclusive, 'wallet_amount_inclusive')
    total_after_coupon = subtotal + shipping - coupon_discount
    if wallet_amount > total_after_coupon:
        raise ValidationError({'wallet_amount_inclusive': 'Wallet contribution cannot exceed the order total.'})
    payable = total_after_coupon - wallet_amount
    final_payment_method = Order.PaymentMethod.WALLET if payable == Decimal('0.00') else Order.PaymentMethod.COD
    if final_payment_method == Order.PaymentMethod.COD and payable > MAX_COD_ORDER_TOTAL:
        raise ValidationError({
            'payment_method': (
                'Cash on Delivery is available only for orders with a payable amount '
                'of ₹10,000 or less after Wallet contribution.'
            ),
        })

    now = timezone.now()
    is_cod = final_payment_method == Order.PaymentMethod.COD
    order = Order(
        customer=customer,
        delivery_address=address,
        **_snapshots(customer, address),
        status=Order.Status.CONFIRMED,
        payment_method=final_payment_method,
        payment_status=Order.PaymentStatus.PENDING if is_cod else Order.PaymentStatus.PAID,
        items_subtotal_inclusive=subtotal,
        shipping_amount_inclusive=shipping,
        coupon_discount_inclusive=coupon_discount,
        coupon_code_snapshot=(coupon_code or '').strip().upper(),
        wallet_amount_inclusive=wallet_amount,
        payable_total_inclusive=payable,
        checkout_idempotency_key=checkout_idempotency_key,
        checkout_request_fingerprint=checkout_request_fingerprint,
        confirmed_at=now,
    )
    if is_cod:
        order._cod_snapshot_creation_authorized = True
    # Both methods write their first status event after item snapshots exist.
    order._defer_creation_history = True
    order.save(using=using)

    created_items = []
    for product_id in sorted(quantities):
        product = product_by_id[product_id]
        quantity = quantities[product_id]
        price = prices_by_id[product_id]
        offer_discount_line = (price.offer_discount_per_unit * quantity).quantize(CENT)
        line_total = (price.final_unit_price * quantity).quantize(CENT)
        item = OrderItem(
            order=order,
            product=product,
            product_name_snapshot=product.name,
            original_unit_price_inclusive=price.original_price,
            discount_percentage_snapshot=price.discount_percentage,
            offer_discount_inclusive_snapshot=offer_discount_line,
            offer_id_snapshot=price.offer_id,
            offer_name_snapshot=price.offer_name,
            unit_price_inclusive=price.final_unit_price,
            quantity=quantity,
            line_total_inclusive=line_total,
        )
        item.save(using=using)
        created_items.append(item)

        _movement(
            product=product,
            movement_type=InventoryMovement.Type.SALE_COMMIT,
            quantity=quantity,
            physical_delta=-quantity,
            reason_code='cod_order_confirmed' if is_cod else 'wallet_order_confirmed',
            reason='Physical inventory committed atomically when checkout was confirmed.',
            order_item=item,
            using=using,
        )

    if wallet_amount > 0:
        from apps.wallet.services import debit_wallet

        debit_wallet(
            customer=customer,
            amount=wallet_amount,
            idempotency_key=idempotency_key or uuid4(),
            reference_type='order',
            reference_id=str(order.pk),
            using=using,
        )

    order._validate_item_snapshot_total()
    history = OrderStatusHistory(
        order=order,
        previous_status=None,
        new_status=order.status,
        actor=customer,
        actor_type=OrderStatusHistory.ActorType.CUSTOMER,
        reason_code='order_created',
        reason='COD order automatically confirmed.' if is_cod else 'Online order awaiting payment.',
    )
    history._order_transition_authorized = True
    history.save(using=using)
    if cart is not None:
        from apps.cart.models import CartItem

        for row in requested_items:
            cart_item_id = row.get('cart_item_id')
            if cart_item_id is None:
                continue
            cart_item = CartItem.objects.using(using).select_for_update().filter(
                pk=cart_item_id, cart=cart,
            ).first()
            snapshot_quantity = row['quantity']
            if cart_item is None or cart_item.quantity < snapshot_quantity:
                continue
            if cart_item.quantity == snapshot_quantity:
                cart_item.delete()
            else:
                cart_item.quantity -= snapshot_quantity
                cart_item.save(using=using, update_fields={'quantity', 'updated_at'})
    return order


def create_cod_order_with_items(*, items, **order_fields):
    """Compatibility service for existing internal callers; prices are re-read."""
    customer = order_fields.get('customer')
    address = order_fields.get('delivery_address')
    if customer is None or address is None:
        raise ValidationError({'order': 'Customer and saved delivery address are required.'})
    using = customer._state.db or 'default'
    requested_items = []
    for item in items:
        product = item.get('product')
        requested_items.append({
            'product_id': getattr(product, 'pk', item.get('product_id')),
            'quantity': item.get('quantity'),
        })
    with transaction.atomic(using=using):
        locked_customer = type(customer)._base_manager.using(using).select_for_update().get(pk=customer.pk)
        locked_address = Address._base_manager.using(using).select_for_update().filter(
            pk=address.pk,
            user=locked_customer,
        ).first()
        if locked_address is None:
            raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
        return _create_order(
            customer=locked_customer,
            address=locked_address,
            payment_method=Order.PaymentMethod.COD,
            shipping_amount_inclusive=order_fields.get('shipping_amount_inclusive', Decimal('0.00')),
            requested_items=requested_items,
            using=using,
        )


def create_order_from_checkout_intent(*, intent, snapshots, products, capture, using, now):
    """Create the Order and its immutable item/history records from a verified quote."""
    from apps.inventory.models import InventoryMovement
    from apps.inventory.services import _movement
    from apps.orders.models import OrderItem, OrderStatusHistory

    with transaction.atomic(using=using):
        payment_method = (
            Order.PaymentMethod.WALLET
            if intent.razorpay_amount_inclusive == 0
            else Order.PaymentMethod.RAZORPAY
        )
        order = Order(
            checkout_intent=intent,
            customer=intent.customer,
            delivery_address_id=intent.delivery_address_id,
            customer_name_snapshot=intent.customer_name_snapshot,
            customer_mobile_snapshot=intent.customer_mobile_snapshot,
            delivery_address_line_1_snapshot=intent.delivery_address_line_1_snapshot,
            delivery_address_line_2_snapshot=intent.delivery_address_line_2_snapshot,
            delivery_city_snapshot=intent.delivery_city_snapshot,
            delivery_state_snapshot=intent.delivery_state_snapshot,
            delivery_postal_code_snapshot=intent.delivery_postal_code_snapshot,
            delivery_country_snapshot=intent.delivery_country_snapshot,
            status=Order.Status.CONFIRMED,
            payment_method=payment_method,
            payment_status=Order.PaymentStatus.PAID,
            currency=intent.currency,
            items_subtotal_inclusive=intent.items_subtotal_inclusive,
            coupon_discount_inclusive=intent.coupon_discount_inclusive,
            coupon_code_snapshot=intent.coupon_code_snapshot,
            shipping_amount_inclusive=intent.shipping_amount_inclusive,
            wallet_amount_inclusive=intent.wallet_amount_inclusive,
            payable_total_inclusive=intent.razorpay_amount_inclusive,
            confirmed_at=now,
            payment_verification_reference=capture.provider_capture_id if capture else None,
            payment_verified_at=capture.captured_at if capture else None,
        )
        order._verified_intent_creation_authorized = payment_method == Order.PaymentMethod.RAZORPAY
        order._intent_snapshot_authorized = True
        order._defer_creation_history = True
        order.save(using=using)
        for snapshot in snapshots:
            product = products[snapshot.product_id]
            item = OrderItem(
                order=order,
                product=product,
                product_name_snapshot=snapshot.product_name_snapshot,
                original_unit_price_inclusive=snapshot.original_unit_price_inclusive,
                discount_percentage_snapshot=snapshot.discount_percentage_snapshot,
                offer_discount_inclusive_snapshot=snapshot.offer_discount_inclusive_snapshot,
                offer_id_snapshot=snapshot.offer_id_snapshot,
                offer_name_snapshot=snapshot.offer_name_snapshot,
                unit_price_inclusive=snapshot.unit_price_inclusive,
                quantity=snapshot.quantity,
                line_total_inclusive=snapshot.line_total_inclusive,
            )
            item._verified_intent_snapshot_authorized = True
            item.save(using=using)
            _movement(
                product=product,
                movement_type=InventoryMovement.Type.SALE_COMMIT,
                quantity=snapshot.quantity,
                physical_delta=-snapshot.quantity,
                reason_code='verified_checkout_intent',
                reason='Stock committed after full availability recheck and verified checkout payment.',
                order_item=item,
                idempotency_key=uuid5(intent.idempotency_key, f'sale-{snapshot.product_id}'),
                using=using,
            )
        order._validate_item_snapshot_total()
        history = OrderStatusHistory(
            order=order,
            previous_status=None,
            new_status=Order.Status.CONFIRMED,
            actor=None if capture else intent.customer,
            actor_type=(
                OrderStatusHistory.ActorType.PROVIDER
                if capture else OrderStatusHistory.ActorType.CUSTOMER
            ),
            reason_code='checkout_intent_fulfilled',
            reason='Checkout was paid and stock committed atomically.',
            requested_payment_status=Order.PaymentStatus.PAID if capture else None,
            idempotency_key=uuid5(intent.idempotency_key, 'order-created-history'),
        )
        history._order_transition_authorized = True
        history.save(using=using)
        return order


def credit_pre_shipment_cancellation_refund_locked(*, order, using):
    """Credit the verified, still-refundable customer payment for a cancellation.

    The caller holds the Order row lock inside the cancellation transaction.
    Related rows are then locked in the shared payment lifecycle order before
    the Wallet service obtains the Wallet row lock.
    """
    from apps.checkout.models import CheckoutIntent
    from apps.wallet.models import Wallet, WalletHold, WalletTransaction
    from apps.wallet.services import WalletOperationError, credit_wallet

    if order.status != Order.Status.CANCELLED:
        raise ValidationError({'refund': 'The order must be cancelled before its refund is calculated.'})
    if order.currency != 'INR':
        raise ValidationError({'refund': 'Only an unambiguous INR payment can be credited automatically.'})

    intent = None
    wallet_contribution = order.wallet_amount_inclusive
    if wallet_contribution > Decimal('0.00') or order.payment_method == Order.PaymentMethod.WALLET:
        if not order.checkout_intent_id:
            raise ValidationError({'refund': 'The original consumed Wallet payment cannot be verified.'})
        intent = CheckoutIntent.objects.using(using).filter(pk=order.checkout_intent_id).first()
        if (
            intent is None
            or intent.customer_id != order.customer_id
            or intent.currency != 'INR'
            or intent.status != CheckoutIntent.Status.FULFILLED
            or intent.wallet_amount_inclusive != wallet_contribution
            or intent.razorpay_amount_inclusive != order.payable_total_inclusive
            or intent.payment_method != order.payment_method
        ):
            raise ValidationError({'refund': 'The original Checkout Intent tender snapshot is inconsistent.'})
    elif order.checkout_intent_id and WalletHold.objects.using(using).filter(
        checkout_intent_id=order.checkout_intent_id,
    ).exists():
        raise ValidationError({'refund': 'A Wallet hold exists without a matching Order Wallet contribution.'})

    capture_filter = Q(order_id=order.pk)
    if order.checkout_intent_id:
        capture_filter |= Q(checkout_intent_id=order.checkout_intent_id)
    captures = list(
        PaymentEvent.objects.using(using).select_for_update()
        .filter(capture_filter, provider='razorpay').order_by('pk')
    )
    capture_ids = [capture.pk for capture in captures]
    refunds = list(
        Refund.objects.using(using).select_for_update()
        .filter(payment_event_id__in=capture_ids).order_by('pk')
    )
    refunds_by_capture = {}
    for refund in refunds:
        if (
            refund.order_id != order.pk
            or refund.provider != 'razorpay'
            or refund.currency != 'INR'
            or refund.amount <= Decimal('0.00')
        ):
            raise ValidationError({'refund': 'A provider refund allocation does not match the Order or INR currency.'})
        refunds_by_capture.setdefault(refund.payment_event_id, []).append(refund)

    unresolved_refund_ids = {
        refund.pk for refund in refunds
        if refund.status in {Refund.Status.REQUESTED, Refund.Status.PROCESSING}
    }
    if unresolved_refund_ids:
        raise CancellationRefundConflict({
            'refund': 'A provider refund is still requested or processing. Retry cancellation after it is resolved.'
        })

    attempt_filter = Q(order_id=order.pk)
    if order.checkout_intent_id:
        attempt_filter |= Q(checkout_intent_id=order.checkout_intent_id)
    attempt_ids = list(
        PaymentAttempt.objects.using(using).filter(attempt_filter).order_by('pk').values_list('pk', flat=True)
    )
    if any(capture.attempt_id not in attempt_ids for capture in captures):
        raise ValidationError({'refund': 'A captured payment attempt is not linked to this Order or Checkout Intent.'})
    provider_operations = list(
        PaymentProviderOperation.objects.using(using).select_for_update()
        .filter(Q(refund_id__in=[refund.pk for refund in refunds])
                | Q(payment_attempt_id__in=attempt_ids)).order_by('pk')
    )
    operations_by_refund = {}
    for operation in provider_operations:
        if operation.refund_id is not None:
            operations_by_refund.setdefault(operation.refund_id, []).append(operation)
    uncertain_operation_statuses = {
        PaymentProviderOperation.Status.PENDING,
        PaymentProviderOperation.Status.SUBMITTING,
        PaymentProviderOperation.Status.UNKNOWN,
        PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
    }
    if any(operation.status in uncertain_operation_statuses for operation in provider_operations):
        raise CancellationRefundConflict({
            'refund': 'A related provider operation has an uncertain outcome and requires reconciliation.'
        })
    attempt_operations = [operation for operation in provider_operations if operation.payment_attempt_id is not None]
    if any(
        operation.status != PaymentProviderOperation.Status.SUCCEEDED
        or operation.provider_reference_id != operation.payment_attempt.provider_order_id
        for operation in attempt_operations
    ):
        raise ValidationError({'refund': 'A provider-order operation does not match the verified capture attempt.'})
    for refund in refunds:
        related_operations = operations_by_refund.get(refund.pk, [])
        if related_operations and (
            len(related_operations) != 1
            or refund.status == Refund.Status.SUCCEEDED
            and related_operations[0].status != PaymentProviderOperation.Status.SUCCEEDED
            or refund.status == Refund.Status.FAILED
            and related_operations[0].status != PaymentProviderOperation.Status.FAILED
        ):
            raise ValidationError({'refund': 'Provider refund records require manual reconciliation.'})

    wallet_ids = set()
    wallet_debit = None
    consumed_hold = None
    if intent is not None and wallet_contribution > Decimal('0.00'):
        consumed_hold = WalletHold.objects.using(using).filter(checkout_intent_id=intent.pk).first()
        if (
            consumed_hold is None
            or consumed_hold.status != WalletHold.Status.CONSUMED
            or consumed_hold.amount != wallet_contribution
        ):
            raise ValidationError({'refund': 'The original Wallet hold is not a matching consumed hold.'})
        wallet_debit = WalletTransaction.objects.using(using).filter(
            idempotency_key=consumed_hold.idempotency_key,
        ).first()
        if (
            wallet_debit is None
            or wallet_debit.wallet_id != consumed_hold.wallet_id
            or wallet_debit.wallet.customer_id != order.customer_id
            or wallet_debit.entry_type != WalletTransaction.EntryType.DEBIT
            or wallet_debit.reason != WalletTransaction.Reason.CHECKOUT_WALLET_DEBIT
            or wallet_debit.amount != wallet_contribution
            or wallet_debit.currency != 'INR'
            or wallet_debit.reference_type != 'checkout_intent'
            or wallet_debit.reference_id != str(intent.pk)
        ):
            raise ValidationError({'refund': 'The original consumed Wallet debit is missing or inconsistent.'})
        wallet_ids.add(wallet_debit.wallet_id)
    elif wallet_contribution != Decimal('0.00'):
        raise ValidationError({'refund': 'The original Wallet contribution cannot be reconciled.'})

    refundable_capture_amount = Decimal('0.00')
    compensation_reasons = {
        WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND,
        WalletTransaction.Reason.EXPIRED_INTENT_LATE_CAPTURE,
        WalletTransaction.Reason.ADDITIONAL_CAPTURE_AUTO_REFUND,
    }
    for capture in captures:
        if capture.processing_status == PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED:
            raise ValidationError({'refund': 'A captured payment requires reconciliation before cancellation refund.'})
        if (
            capture.currency != 'INR'
            or capture.amount <= Decimal('0.00')
            or capture.attempt_id is None
            or capture.attempt.provider != 'razorpay'
            or capture.attempt.currency != capture.currency
            or capture.attempt.amount != capture.amount
            or capture.attempt.status != capture.attempt.Status.CAPTURED
            or not (capture.attempt.provider_order_id or '').strip()
            or not (
                capture.attempt.order_id == order.pk
                or order.checkout_intent_id
                and capture.attempt.checkout_intent_id == order.checkout_intent_id
            )
            or not (
                capture.order_id == order.pk
                or order.checkout_intent_id
                and capture.checkout_intent_id == order.checkout_intent_id
            )
        ):
            raise ValidationError({'refund': 'A captured payment does not match the Order, attempt, amount, or INR currency.'})

        capture_refunds = refunds_by_capture.get(capture.pk, [])
        if capture.processing_status == PaymentEvent.ProcessingStatus.REFUND_PENDING and not capture_refunds:
            raise ValidationError({'refund': 'A capture marked refund-pending has no matching provider allocation.'})
        if capture.processing_status not in {
            PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
            PaymentEvent.ProcessingStatus.REFUND_PENDING,
            PaymentEvent.ProcessingStatus.WALLET_CREDITED,
        }:
            raise ValidationError({'refund': 'A captured payment is not in a final verified state.'})

        allocated = sum(
            (refund.amount for refund in capture_refunds if refund.status == Refund.Status.SUCCEEDED),
            Decimal('0.00'),
        )
        if allocated > capture.amount:
            raise ValidationError({'refund': 'Provider refund allocations exceed the verified capture.'})

        compensation_entries = list(WalletTransaction.objects.using(using).filter(
            reference_type='payment_capture',
            reference_id=capture.provider_capture_id,
        ).order_by('pk'))
        if len(compensation_entries) > 1:
            raise ValidationError({'refund': 'Capture-linked Wallet compensation is duplicated.'})
        compensation = Decimal('0.00')
        if compensation_entries:
            entry = compensation_entries[0]
            expected_keys = {
                WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND: {
                    uuid5(NAMESPACE_URL, f'idl-verified-capture-wallet:{capture.provider_capture_id}'),
                    uuid5(NAMESPACE_URL, f'idl-stock-shortage-wallet:{capture.provider}:{capture.provider_capture_id}'),
                },
                WalletTransaction.Reason.EXPIRED_INTENT_LATE_CAPTURE: {
                    uuid5(NAMESPACE_URL, f'idl-stock-shortage-wallet:{capture.provider}:{capture.provider_capture_id}'),
                },
                WalletTransaction.Reason.ADDITIONAL_CAPTURE_AUTO_REFUND: {
                    uuid5(NAMESPACE_URL, f'idl-additional-capture-wallet:{capture.provider}:{capture.provider_capture_id}'),
                },
            }
            if (
                entry.wallet.customer_id != order.customer_id
                or entry.entry_type != WalletTransaction.EntryType.CREDIT
                or entry.reason not in compensation_reasons
                or entry.idempotency_key not in expected_keys.get(entry.reason, set())
                or entry.amount != capture.amount
                or entry.currency != 'INR'
            ):
                raise ValidationError({'refund': 'Capture-linked Wallet compensation does not match its verified capture.'})
            if capture.processing_status != PaymentEvent.ProcessingStatus.WALLET_CREDITED:
                raise ValidationError({'refund': 'Capture-linked Wallet compensation conflicts with the capture status.'})
            wallet_ids.add(entry.wallet_id)
            compensation = entry.amount
        elif capture.processing_status == PaymentEvent.ProcessingStatus.WALLET_CREDITED:
            raise ValidationError({'refund': 'A Wallet-credited capture has no matching Wallet ledger entry.'})

        if allocated + compensation > capture.amount:
            raise ValidationError({'refund': 'Existing provider and Wallet allocations exceed the verified capture.'})
        refundable_capture_amount += capture.amount - allocated - compensation

    if order.payment_method == Order.PaymentMethod.RAZORPAY:
        if order.payment_status == Order.PaymentStatus.PAID and not captures:
            raise ValidationError({'refund': 'A paid Order has no verified capture to reconcile.'})
    elif order.payment_method == Order.PaymentMethod.WALLET:
        if captures or wallet_contribution <= Decimal('0.00'):
            raise ValidationError({'refund': 'The Wallet-only payment records are inconsistent.'})
    else:
        return None

    order_total = (
        order.items_subtotal_inclusive
        + order.shipping_amount_inclusive
        - order.coupon_discount_inclusive
    )
    if order_total < Decimal('0.00') or wallet_contribution + order.payable_total_inclusive != order_total:
        raise ValidationError({'refund': 'The original Order tender totals cannot be reconciled exactly.'})
    if intent is not None and (
        intent.items_subtotal_inclusive
        + intent.shipping_amount_inclusive
        - intent.coupon_discount_inclusive != order_total
    ):
        raise ValidationError({'refund': 'The immutable Checkout Intent total does not match the Order.'})

    total_paid = wallet_contribution + sum(
        (capture.amount for capture in captures), Decimal('0.00'),
    )
    credit_amount = wallet_contribution + refundable_capture_amount
    if credit_amount < Decimal('0.00') or credit_amount > total_paid:
        raise ValidationError({'refund': 'The calculated Wallet credit exceeds verified original payments.'})

    if credit_amount == Decimal('0.00'):
        return None

    if not wallet_ids:
        wallet_id = Wallet.objects.using(using).filter(customer_id=order.customer_id).values_list('pk', flat=True).first()
        if wallet_id is not None:
            wallet_ids.add(wallet_id)
    if wallet_ids:
        locked_wallets = list(
            Wallet.objects.using(using).select_for_update().filter(pk__in=wallet_ids).order_by('pk')
        )
        if len(locked_wallets) != len(wallet_ids) or any(
            wallet.customer_id != order.customer_id for wallet in locked_wallets
        ):
            raise ValidationError({'refund': 'A related Wallet account is missing or inconsistent.'})

    try:
        return credit_wallet(
            customer=order.customer,
            amount=credit_amount,
            reason=WalletTransaction.Reason.PRE_SHIPMENT_CANCELLATION_AUTO_REFUND,
            idempotency_key=uuid5(
                NAMESPACE_URL,
                f'idl-order-pre-shipment-cancellation-wallet-refund:{order.pk}',
            ),
            reference_type='order_pre_shipment_cancellation',
            reference_id=str(order.pk),
            using=using,
        )
    except WalletOperationError as exc:
        raise ValidationError({'refund': str(exc)}) from exc










