from decimal import Decimal
import hashlib
import json
from uuid import NAMESPACE_URL, uuid4, uuid5

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.addresses.models import Address
from apps.cart.models import Cart, CartItem
from apps.checkout.models import CheckoutIntent
from apps.orders.models import Order
from common.money import _money


class CheckoutIntentReplayConflict(ValidationError):
    """An active checkout's address or cart changed after its quote was created."""

    def __init__(self, detail, *, intent):
        self.intent = intent
        super().__init__(detail)


class CheckoutWalletBalanceInsufficient(Exception):
    """A new checkout's Wallet hold could not be established."""


class CheckoutRequestReplayConflict(ValidationError):
    """An idempotency key was reused for a different checkout request."""


def _normalize_checkout_cart_snapshot(cart_snapshot):
    if not isinstance(cart_snapshot, (list, tuple)) or not cart_snapshot:
        raise ValidationError({'cart_snapshot': 'A non-empty cart snapshot is required.'})
    normalized = []
    seen_product_ids = set()
    for item in cart_snapshot:
        if not isinstance(item, dict):
            raise ValidationError({'cart_snapshot': 'Each cart snapshot item must be an object.'})
        product_id = item.get('product_id')
        quantity = item.get('quantity')
        if (
            isinstance(product_id, bool)
            or not isinstance(product_id, int)
            or product_id <= 0
            or isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or quantity <= 0
        ):
            raise ValidationError({'cart_snapshot': 'Cart snapshot product IDs and quantities must be positive integers.'})
        if product_id in seen_product_ids:
            raise ValidationError({'cart_snapshot': 'Each product must appear only once in the cart snapshot.'})
        seen_product_ids.add(product_id)
        normalized.append({'product_id': product_id, 'quantity': quantity})
    return sorted(normalized, key=lambda item: item['product_id'])


def _normalize_buy_now_item(buy_now_item):
    if buy_now_item is None:
        return None
    if not isinstance(buy_now_item, dict):
        raise ValidationError({'buy_now_item': 'Buy Now item must be an object.'})
    product_id = buy_now_item.get('product_id')
    quantity = buy_now_item.get('quantity')
    if (
        isinstance(product_id, bool)
        or not isinstance(product_id, int)
        or product_id <= 0
        or isinstance(quantity, bool)
        or not isinstance(quantity, int)
        or quantity <= 0
    ):
        raise ValidationError({'buy_now_item': 'Buy Now product ID and quantity must be positive integers.'})
    return {'product_id': product_id, 'quantity': quantity}


def _checkout_request_fingerprint(*, customer_id, address_id, payment_method,
                                  coupon_code, wallet_amount, cart_snapshot,
                                  buy_now_item=None):
    canonical_request = {
        'version': 1,
        'customer_id': customer_id,
        'delivery_address_id': address_id,
        'payment_method': payment_method,
        'coupon_code': (coupon_code or '').strip().upper(),
        'wallet_amount_inclusive': format(wallet_amount, '.2f'),
        'cart_snapshot': cart_snapshot,
    }
    if buy_now_item is not None:
        canonical_request['buy_now_item'] = buy_now_item
    encoded = json.dumps(canonical_request, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def create_order_from_cart(*, customer, delivery_address, payment_method,
                           shipping_amount_inclusive=None, coupon_code=None,
                           wallet_amount_inclusive=Decimal('0.00'), idempotency_key=None,
                           cart_snapshot=None, buy_now_item=None):
    """Create COD directly; online and wallet payments use an immutable intent."""
    normalized_buy_now = _normalize_buy_now_item(buy_now_item)
    if normalized_buy_now is not None and cart_snapshot is not None:
        raise ValidationError({'buy_now_item': 'Buy Now checkout cannot be combined with a cart snapshot.'})
    if payment_method in {Order.PaymentMethod.RAZORPAY, Order.PaymentMethod.WALLET}:
        return create_checkout_intent_from_cart(
            customer=customer,
            delivery_address=delivery_address,
            payment_method=payment_method,
            coupon_code=coupon_code,
            wallet_amount_inclusive=wallet_amount_inclusive,
            idempotency_key=idempotency_key,
            shipping_amount_inclusive=shipping_amount_inclusive,
            buy_now_item=normalized_buy_now,
        )
    from apps.orders.services import _create_order
    from apps.products.services import get_order_shipping_amount_inclusive
    from apps.wallet.services import InsufficientWalletBalance

    wallet_amount = _money(wallet_amount_inclusive, 'wallet_amount_inclusive')
    is_cod_wallet_checkout = payment_method == Order.PaymentMethod.COD and wallet_amount > 0
    normalized_snapshot = None
    request_fingerprint = None
    requested_address_id = getattr(delivery_address, 'pk', delivery_address)
    if is_cod_wallet_checkout:
        if idempotency_key is None:
            raise ValidationError({'idempotency_key': 'An idempotency key is required for COD with Wallet.'})
        if normalized_buy_now is None:
            normalized_snapshot = _normalize_checkout_cart_snapshot(cart_snapshot)
        request_fingerprint = _checkout_request_fingerprint(
            customer_id=customer.pk,
            address_id=requested_address_id,
            payment_method=payment_method,
            coupon_code=coupon_code,
            wallet_amount=wallet_amount,
            cart_snapshot=normalized_snapshot,
            buy_now_item=normalized_buy_now,
        )
    elif cart_snapshot is not None:
        raise ValidationError({'cart_snapshot': 'Cart snapshots are only accepted for COD with a Wallet contribution.'})

    using = customer._state.db or 'default'
    with transaction.atomic(using=using):
        user_model = Order._meta.get_field('customer').remote_field.model
        locked_customer = user_model._base_manager.using(using).select_for_update().get(pk=customer.pk)
        if (
            locked_customer.role != 'customer'
            or not locked_customer.is_active
            or locked_customer.is_blocked
        ):
            raise ValidationError({'customer': 'Only an active customer may create an order.'})
        if idempotency_key is not None:
            existing_order = Order.objects.using(using).select_for_update().filter(
                customer=locked_customer,
                checkout_idempotency_key=idempotency_key,
            ).first()
            if existing_order is not None:
                if (
                    request_fingerprint is not None
                    and existing_order.checkout_request_fingerprint == request_fingerprint
                ):
                    return existing_order
                raise CheckoutRequestReplayConflict({
                    'idempotency_key': ['This key already belongs to a different checkout request.'],
                })
            if CheckoutIntent.objects.using(using).filter(
                customer=locked_customer,
                idempotency_key=idempotency_key,
            ).exists():
                raise CheckoutRequestReplayConflict({
                    'idempotency_key': ['This key already belongs to a different checkout request.'],
                })
        # A completed keyed replay returns above without depending on current
        # configuration. New checkouts still lock and use the current value.
        if shipping_amount_inclusive is None:
            shipping_amount_inclusive = get_order_shipping_amount_inclusive(
                using=using,
                lock=True,
            )
        address = Address._base_manager.using(using).select_for_update().filter(
            pk=getattr(delivery_address, 'pk', delivery_address),
            user=locked_customer,
        ).first()
        if address is None:
            raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
        if normalized_buy_now is not None:
            cart = None
            requested_items = [{
                'cart_item_id': None,
                'product_id': normalized_buy_now['product_id'],
                'quantity': normalized_buy_now['quantity'],
            }]
        else:
            cart, _ = Cart.objects.using(using).get_or_create(customer=locked_customer)
            cart = Cart.objects.using(using).select_for_update().get(pk=cart.pk)
            requested_items = list(
                CartItem.objects.using(using).select_for_update().filter(cart=cart)
                .order_by('product_id').values('id', 'product_id', 'quantity')
            )
            if is_cod_wallet_checkout:
                actual_snapshot = [
                    {'product_id': row['product_id'], 'quantity': row['quantity']}
                    for row in requested_items
                ]
                if normalized_snapshot != actual_snapshot:
                    raise ValidationError({
                        'cart_snapshot': ['The cart changed before checkout. Review your cart and retry.'],
                    })
            requested_items = [
                {
                    'cart_item_id': row['id'],
                    'product_id': row['product_id'],
                    'quantity': row['quantity'],
                }
                for row in requested_items
            ]
        try:
            return _create_order(
                customer=locked_customer,
                address=address,
                payment_method=payment_method,
                shipping_amount_inclusive=shipping_amount_inclusive,
                requested_items=requested_items,
                cart=cart,
                using=using,
                coupon_code=coupon_code,
                wallet_amount_inclusive=wallet_amount,
                idempotency_key=idempotency_key,
                checkout_idempotency_key=idempotency_key if is_cod_wallet_checkout else None,
                checkout_request_fingerprint=request_fingerprint,
            )
        except InsufficientWalletBalance as exc:
            # Raising inside the atomic block rolls back order, stock and ledger changes.
            raise CheckoutWalletBalanceInsufficient from exc


def confirmed_checkout_intent_wallet_credit_amount(*, intent_id, customer, using='default'):
    """Return a Wallet-compensated capture total only when the ledger proves it."""
    from apps.checkout.models import CheckoutIntent
    from apps.payments.models import PaymentAttempt, PaymentEvent
    from apps.wallet.models import WalletTransaction

    with transaction.atomic(using=using):
        intent = CheckoutIntent.objects.using(using).select_for_update().filter(
            pk=intent_id,
            customer_id=customer.pk,
        ).first()
        if intent is None or intent.status not in {
            CheckoutIntent.Status.WALLET_CREDITED,
            CheckoutIntent.Status.EXPIRED,
        }:
            return None
        if Order.objects.using(using).filter(checkout_intent_id=intent.pk).exists():
            return None

        captures = list(
            PaymentEvent.objects.using(using).select_related('attempt')
            .filter(checkout_intent=intent).order_by('pk')
        )
        if not captures or any(
            capture.processing_status != PaymentEvent.ProcessingStatus.WALLET_CREDITED
            for capture in captures
        ):
            return None

        expected_reason = (
            WalletTransaction.Reason.EXPIRED_INTENT_LATE_CAPTURE
            if intent.status == CheckoutIntent.Status.EXPIRED
            else WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND
        )
        credited_total = Decimal('0.00')
        for capture in captures:
            attempt = capture.attempt
            if (
                capture.provider != 'razorpay'
                or capture.currency != 'INR'
                or capture.amount <= Decimal('0.00')
                or capture.amount != intent.razorpay_amount_inclusive
                or attempt is None
                or attempt.checkout_intent_id != intent.pk
                or attempt.provider != 'razorpay'
                or attempt.status != PaymentAttempt.Status.CAPTURED
                or attempt.amount != capture.amount
                or attempt.currency != capture.currency
                or not (attempt.provider_order_id or '').strip()
            ):
                return None

            ledger_entries = list(
                WalletTransaction.objects.using(using).select_related('wallet').filter(
                    reference_type='payment_capture',
                    reference_id=capture.provider_capture_id,
                )
            )
            expected_key = uuid5(
                NAMESPACE_URL,
                f'idl-stock-shortage-wallet:{capture.provider}:{capture.provider_capture_id}',
            )
            if len(ledger_entries) != 1:
                return None
            entry = ledger_entries[0]
            if (
                entry.wallet.customer_id != intent.customer_id
                or entry.entry_type != WalletTransaction.EntryType.CREDIT
                or entry.reason != expected_reason
                or entry.idempotency_key != expected_key
                or entry.amount != capture.amount
                or entry.currency != capture.currency
            ):
                return None
            credited_total += entry.amount

        return credited_total


def create_checkout_intent_from_cart(*, customer, delivery_address, payment_method,
                                     coupon_code=None, wallet_amount_inclusive=Decimal('0.00'),
                                     idempotency_key=None, shipping_amount_inclusive=None,
                                     buy_now_item=None):
    """Snapshot a cart or isolated Buy Now item without creating an Order or reserving stock."""
    from apps.products.services import get_order_shipping_amount_inclusive, _validate_quantity
    from apps.products.pricing import calculate_product_price
    from apps.inventory.services import _lock_products
    from apps.checkout.models import CheckoutIntent, CheckoutIntentItem
    from apps.wallet.services import InsufficientWalletBalance, hold_wallet_funds
    from apps.coupons.services import CouponError, calculate_coupon_discount

    normalized_buy_now = _normalize_buy_now_item(buy_now_item)
    if payment_method not in {Order.PaymentMethod.RAZORPAY, Order.PaymentMethod.WALLET}:
        raise ValidationError({'payment_method': 'Checkout Intent supports Razorpay or full Wallet payment.'})
    key = idempotency_key or uuid4()
    using = customer._state.db or 'default'
    with transaction.atomic(using=using):
        if Order.objects.using(using).filter(
            customer_id=customer.pk,
            checkout_idempotency_key=key,
        ).exists():
            raise CheckoutRequestReplayConflict({
                'idempotency_key': ['This key already belongs to a different checkout request.'],
            })
        existing = CheckoutIntent.objects.using(using).select_for_update().filter(idempotency_key=key).first()
        if existing:
            if (existing.customer_id != customer.pk
                    or existing.payment_method != payment_method
                    or existing.coupon_code_snapshot != (coupon_code or '').strip().upper()
                    or existing.wallet_amount_inclusive != _money(wallet_amount_inclusive, 'wallet_amount_inclusive')):
                raise ValidationError({'idempotency_key': 'This key already belongs to a different checkout request.'})
            if existing.status == CheckoutIntent.Status.ACTIVE:
                requested_address_id = getattr(delivery_address, 'pk', delivery_address)
                address = Address.objects.using(using).select_for_update().filter(
                    pk=requested_address_id,
                    user_id=existing.customer_id,
                ).first()
                address_matches = bool(
                    address
                    and existing.delivery_address_id == address.pk
                    and (
                        address.full_name,
                        address.phone_number,
                        address.address_line_1,
                        address.address_line_2,
                        address.city,
                        address.state,
                        address.postal_code,
                        address.country,
                    ) == (
                        existing.customer_name_snapshot,
                        existing.customer_mobile_snapshot,
                        existing.delivery_address_line_1_snapshot,
                        existing.delivery_address_line_2_snapshot,
                        existing.delivery_city_snapshot,
                        existing.delivery_state_snapshot,
                        existing.delivery_postal_code_snapshot,
                        existing.delivery_country_snapshot,
                    )
                )
                if normalized_buy_now is not None:
                    current_items = [(
                        None,
                        normalized_buy_now['product_id'],
                        normalized_buy_now['quantity'],
                    )]
                else:
                    cart = Cart.objects.using(using).select_for_update().filter(
                        customer_id=existing.customer_id,
                    ).first()
                    current_items = []
                    if cart is not None:
                        current_items = list(
                            CartItem.objects.using(using).select_for_update()
                            .filter(cart=cart).order_by('product_id', 'pk')
                            .values_list('pk', 'product_id', 'quantity')
                        )
                snapshot_items = list(
                    CheckoutIntentItem.objects.using(using).select_for_update()
                    .filter(intent=existing).order_by('product_id', 'pk')
                    .values_list('cart_item_id_snapshot', 'product_id', 'quantity')
                )
                if not address_matches or current_items != snapshot_items:
                    raise CheckoutIntentReplayConflict({
                        'idempotency_key': [
                            'The active checkout address or cart has changed. Explicitly cancel this checkout intent before starting a new attempt.'
                        ],
                    }, intent=existing)
            if (existing.payment_method == Order.PaymentMethod.WALLET
                    and existing.status == CheckoutIntent.Status.ACTIVE):
                fulfill_checkout_intent(intent_id=existing.pk, using=using)
                existing.refresh_from_db(using=using)
            return existing

        user_model = Order._meta.get_field('customer').remote_field.model
        locked_customer = user_model._base_manager.using(using).select_for_update().get(pk=customer.pk)
        if locked_customer.role != 'customer' or not locked_customer.is_active or locked_customer.is_blocked:
            raise ValidationError({'customer': 'Only an active customer may check out.'})
        if Order.objects.using(using).filter(
            customer=locked_customer,
            checkout_idempotency_key=key,
        ).exists():
            raise CheckoutRequestReplayConflict({
                'idempotency_key': ['This key already belongs to a different checkout request.'],
            })
        address = Address._base_manager.using(using).select_for_update().filter(
            pk=getattr(delivery_address, 'pk', delivery_address), user=locked_customer,
        ).first()
        if address is None:
            raise ValidationError({'delivery_address': 'Select one of your saved delivery addresses.'})
        if normalized_buy_now is not None:
            rows = [{
                'id': None,
                'product_id': normalized_buy_now['product_id'],
                'quantity': normalized_buy_now['quantity'],
            }]
        else:
            cart, _ = Cart.objects.using(using).get_or_create(customer=locked_customer)
            cart = Cart.objects.using(using).select_for_update().get(pk=cart.pk)
            rows = list(CartItem.objects.using(using).filter(cart=cart).order_by('product_id').values(
                'id', 'product_id', 'quantity',
            ))
            if not rows:
                raise ValidationError({'items': 'An order cannot be created without cart items.'})
        products = _lock_products([row['product_id'] for row in rows], using=using)
        from apps.offers.services import resolve_product_unit_pricing

        for row in rows:
            product = products[row['product_id']]
            _validate_quantity(product, row['quantity'])
        unit_prices = resolve_product_unit_pricing(
            [products[row['product_id']] for row in rows],
            using=using,
        )
        subtotal = sum(
            (unit_prices[row['product_id']].final_unit_price * row['quantity'] for row in rows),
            Decimal('0.00'),
        ).quantize(Decimal('0.01'))
        shipping = (
            _money(shipping_amount_inclusive, 'shipping_amount_inclusive')
            if shipping_amount_inclusive is not None
            else get_order_shipping_amount_inclusive(using=using, lock=True)
        )
        try:
            coupon_discount = calculate_coupon_discount(
                code=coupon_code, discounted_product_subtotal=subtotal, using=using,
            )
        except CouponError as exc:
            raise ValidationError({'coupon_code': str(exc)}) from exc
        wallet_amount = _money(wallet_amount_inclusive, 'wallet_amount_inclusive')
        full_total = subtotal + shipping - coupon_discount
        if wallet_amount > full_total:
            raise ValidationError({'wallet_amount_inclusive': 'Wallet contribution cannot exceed the checkout total.'})
        razorpay_amount = full_total - wallet_amount
        if payment_method == Order.PaymentMethod.WALLET and razorpay_amount != 0:
            raise ValidationError({'wallet_amount_inclusive': 'Wallet-only checkout must cover the full total.'})
        if payment_method == Order.PaymentMethod.RAZORPAY and razorpay_amount <= 0:
            raise ValidationError({'wallet_amount_inclusive': 'Select Wallet payment for a fully wallet-paid checkout.'})

        address_snapshot = {
            'customer_name_snapshot': address.full_name,
            'customer_mobile_snapshot': address.phone_number,
            'delivery_address_line_1_snapshot': address.address_line_1,
            'delivery_address_line_2_snapshot': address.address_line_2,
            'delivery_city_snapshot': address.city,
            'delivery_state_snapshot': address.state,
            'delivery_postal_code_snapshot': address.postal_code,
            'delivery_country_snapshot': address.country,
        }
        intent = CheckoutIntent.objects.using(using).create(
            customer=locked_customer,
            delivery_address=address,
            **address_snapshot,
            payment_method=payment_method,
            items_subtotal_inclusive=subtotal,
            coupon_code_snapshot=(coupon_code or '').strip().upper(),
            coupon_discount_inclusive=coupon_discount,
            shipping_amount_inclusive=shipping,
            wallet_amount_inclusive=wallet_amount,
            razorpay_amount_inclusive=razorpay_amount,
            idempotency_key=key,
        )
        for row in rows:
            product = products[row['product_id']]
            price = unit_prices[product.pk]
            quantity = row['quantity']
            offer_discount_line = (price.offer_discount_per_unit * quantity).quantize(Decimal('0.01'))
            line_total = (price.final_unit_price * quantity).quantize(Decimal('0.01'))
            CheckoutIntentItem.objects.using(using).create(
                intent=intent,
                product=product,
                cart_item_id_snapshot=row['id'],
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
        if wallet_amount:
            try:
                hold_wallet_funds(
                    customer=locked_customer,
                    amount=wallet_amount,
                    checkout_intent=intent,
                    idempotency_key=uuid5(key, 'wallet-hold'),
                    using=using,
                )
            except InsufficientWalletBalance as exc:
                raise CheckoutWalletBalanceInsufficient from exc
        if payment_method == Order.PaymentMethod.RAZORPAY:
            from apps.payments.models import PaymentAttempt

            PaymentAttempt.objects.using(using).create(
                checkout_intent=intent,
                attempt_number=1,
                amount=razorpay_amount,
                currency='INR',
                idempotency_key=uuid5(key, 'payment-attempt-1'),
            )

    if payment_method == Order.PaymentMethod.WALLET:
        fulfill_checkout_intent(intent_id=intent.pk, using=using)
        intent.refresh_from_db(using=using)
    return intent


def _consume_intent_cart_snapshot(intent, *, using, locked_cart=None):
    from apps.cart.models import CartItem

    cart = locked_cart or Cart.objects.using(using).select_for_update().filter(
        customer_id=intent.customer_id,
    ).first()
    if cart is None:
        return
    snapshots = list(intent.items.order_by('cart_item_id_snapshot').values(
        'cart_item_id_snapshot', 'quantity',
    ))
    for row in snapshots:
        if row['cart_item_id_snapshot'] is None:
            continue
        item = CartItem.objects.using(using).select_for_update().filter(
            pk=row['cart_item_id_snapshot'], cart=cart,
        ).first()
        if item is None or item.quantity < row['quantity']:
            continue
        if item.quantity == row['quantity']:
            item.delete()
        else:
            item.quantity -= row['quantity']
            item.save(using=using, update_fields={'quantity', 'updated_at'})


def cancel_checkout_intent(*, intent_id, customer, using='default'):
    """Expire only on an explicit customer action; never on a timer."""
    from apps.checkout.models import CheckoutIntent
    from apps.wallet.services import release_wallet_hold

    with transaction.atomic(using=using):
        intent = CheckoutIntent.objects.using(using).select_for_update().filter(
            pk=intent_id, customer=customer,
        ).first()
        if intent is None:
            raise CheckoutIntent.DoesNotExist
        if intent.status == CheckoutIntent.Status.EXPIRED:
            return intent
        if intent.status != CheckoutIntent.Status.ACTIVE:
            raise ValidationError({'intent': 'A completed checkout intent cannot be expired.'})
        hold = getattr(intent, 'wallet_hold', None)
        if hold and hold.status == hold.Status.ACTIVE:
            release_wallet_hold(hold_id=hold.pk, customer=customer, using=using)
        intent.status = CheckoutIntent.Status.EXPIRED
        intent.resolved_at = timezone.now()
        CheckoutIntent._base_manager.using(using).filter(pk=intent.pk).update(
            status=intent.status, resolved_at=intent.resolved_at, updated_at=timezone.now(),
        )
        return intent


def fulfill_checkout_intent(*, intent_id, payment_event_id=None, using='default'):
    """Atomically recheck all stock, create exactly one Order, or compensate capture."""
    from apps.products.constants import MAX_CART_ITEM_QUANTITY
    from apps.category.models import Category
    from apps.products.models import Product
    from apps.checkout.models import CheckoutIntent, CheckoutIntentItem
    from apps.orders.services import create_order_from_checkout_intent
    from apps.payments.models import PaymentEvent
    from apps.payments.services import update_checkout_capture_processing_status
    from apps.wallet.models import WalletHold, WalletTransaction
    from apps.wallet.services import consume_wallet_hold, credit_wallet, release_wallet_hold

    with transaction.atomic(using=using):
        intent = CheckoutIntent.objects.using(using).select_for_update().select_related('customer').get(pk=intent_id)
        existing_order = Order.objects.using(using).filter(checkout_intent=intent).first()
        if existing_order:
            if payment_event_id is None:
                return existing_order
            capture = PaymentEvent.objects.using(using).select_for_update().get(
                pk=payment_event_id, checkout_intent=intent,
            )
            if capture.processing_status == PaymentEvent.ProcessingStatus.INTENT_CAPTURED:
                credit_wallet(
                    customer=intent.customer,
                    amount=capture.amount,
                    reason=WalletTransaction.Reason.ADDITIONAL_CAPTURE_AUTO_REFUND,
                    idempotency_key=uuid5(
                        NAMESPACE_URL,
                        f'idl-additional-capture-wallet:{capture.provider}:{capture.provider_capture_id}',
                    ),
                    reference_type='payment_capture',
                    reference_id=capture.provider_capture_id,
                    using=using,
                )
                update_checkout_capture_processing_status(
                    capture=capture,
                    processing_status=PaymentEvent.ProcessingStatus.WALLET_CREDITED,
                    using=using,
                )
                return None
            if capture.processing_status in {
                PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
                PaymentEvent.ProcessingStatus.WALLET_CREDITED,
                PaymentEvent.ProcessingStatus.RECONCILIATION_REQUIRED,
            }:
                return existing_order
            raise ValidationError({'payment_event': 'The capture is not eligible for reconciliation.'})
        # Match cart-first lock ordering used by intent creation so concurrent
        # checkout updates cannot deadlock against fulfilment.
        locked_cart = Cart.objects.using(using).select_for_update().filter(
            customer_id=intent.customer_id,
        ).first()
        capture = None
        if payment_event_id is not None:
            capture = PaymentEvent.objects.using(using).select_for_update().get(
                pk=payment_event_id, checkout_intent=intent,
            )
            if capture.processing_status in {
                PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
                PaymentEvent.ProcessingStatus.WALLET_CREDITED,
            }:
                return None
            if capture.processing_status != PaymentEvent.ProcessingStatus.INTENT_CAPTURED:
                raise ValidationError({'payment_event': 'The capture is not awaiting fulfilment.'})
            if (
                capture.amount != intent.razorpay_amount_inclusive
                and intent.status != CheckoutIntent.Status.EXPIRED
            ):
                raise ValidationError({'payment_event': 'Captured amount does not match the immutable intent.'})

        items = list(CheckoutIntentItem.objects.using(using).filter(intent=intent).order_by('product_id'))
        if not items:
            raise ValidationError({'items': 'Checkout intent has no item snapshots.'})
        product_ids = sorted({item.product_id for item in items})
        products = {
            product.pk: product
            for product in Product._base_manager.using(using).select_for_update()
            .filter(pk__in=product_ids).order_by('pk')
        }
        categories = {
            category.pk: category
            for category in Category._base_manager.using(using).select_for_update()
            .filter(pk__in=sorted({p.category_id for p in products.values()})).order_by('pk')
        }
        enough_stock = len(products) == len(product_ids)
        for item in items:
            product = products.get(item.product_id)
            category = categories.get(product.category_id) if product else None
            if (
                product is None
                or category is None
                or product.is_deleted
                or not product.is_published
                or category.is_deleted
                or not category.is_active
                or item.quantity > min(MAX_CART_ITEM_QUANTITY, product.maximum_quantity_per_customer)
                or product.available_stock < item.quantity
            ):
                enough_stock = False

        hold = WalletHold.objects.using(using).select_for_update().filter(checkout_intent=intent).first()
        if intent.status != CheckoutIntent.Status.ACTIVE or not enough_stock:
            if hold and hold.status == WalletHold.Status.ACTIVE:
                release_wallet_hold(hold_id=hold.pk, customer=intent.customer, using=using)
            if capture is None:
                CheckoutIntent._base_manager.using(using).filter(pk=intent.pk).update(
                    status=CheckoutIntent.Status.STOCK_UNAVAILABLE,
                    resolved_at=timezone.now(), updated_at=timezone.now(),
                )
                return None
            credit_key = uuid5(NAMESPACE_URL, f'idl-stock-shortage-wallet:{capture.provider}:{capture.provider_capture_id}')
            credit_wallet(
                customer=intent.customer,
                amount=capture.amount,
                reason=(
                    WalletTransaction.Reason.EXPIRED_INTENT_LATE_CAPTURE
                    if intent.status == CheckoutIntent.Status.EXPIRED
                    else WalletTransaction.Reason.STOCK_SHORTAGE_AUTO_REFUND
                ),
                idempotency_key=credit_key,
                reference_type='payment_capture',
                reference_id=capture.provider_capture_id,
                using=using,
            )
            update_checkout_capture_processing_status(
                capture=capture,
                processing_status=PaymentEvent.ProcessingStatus.WALLET_CREDITED,
                using=using,
            )
            if intent.status == CheckoutIntent.Status.ACTIVE:
                CheckoutIntent._base_manager.using(using).filter(pk=intent.pk).update(
                    status=CheckoutIntent.Status.WALLET_CREDITED,
                    resolved_at=timezone.now(), updated_at=timezone.now(),
                )
            return None

        if hold and hold.status == hold.Status.ACTIVE:
            consume_wallet_hold(hold_id=hold.pk, customer=intent.customer, using=using)
        now = timezone.now()
        order = create_order_from_checkout_intent(
            intent=intent,
            snapshots=items,
            products=products,
            capture=capture,
            using=using,
            now=now,
        )
        _consume_intent_cart_snapshot(intent, using=using, locked_cart=locked_cart)
        CheckoutIntent._base_manager.using(using).filter(pk=intent.pk).update(
            status=CheckoutIntent.Status.FULFILLED, resolved_at=now, updated_at=now,
        )
        if capture:
            # The event's intent identity is retained for audit; it is not reassigned to Order.
            update_checkout_capture_processing_status(
                capture=capture,
                processing_status=PaymentEvent.ProcessingStatus.INVENTORY_COMMITTED,
                using=using,
            )
        return order


def lookup_checkout_attempt_status(*, idempotency_key, customer, using='default'):
    """Read-only lookup of a customer's checkout attempt by idempotency key.

    Never creates or mutates orders, intents, payments, wallet holds, or inventory.
    Never discloses records belonging to another customer.
    """
    from apps.payments.models import (
        PaymentAttempt,
        PaymentEvent,
        PaymentProviderOperation,
        RazorpayWebhookEvent,
    )
    from apps.wallet.models import WalletHold, WalletTransaction

    with transaction.atomic(using=using):
        existing_order = (
            Order.objects.using(using)
            .filter(customer=customer, checkout_idempotency_key=idempotency_key)
            .first()
        )
        if existing_order is not None:
            return {
                'state': 'order_created',
                'order': existing_order,
                'intent': None,
                'credited_amount_inclusive': None,
            }

        # Lock only CheckoutIntent (no nullable outer-join select_related) so
        # PostgreSQL allows FOR UPDATE and lock ordering matches capture,
        # fulfilment, cancellation, and compensation services.
        intent = (
            CheckoutIntent.objects.using(using)
            .select_for_update()
            .filter(customer=customer, idempotency_key=idempotency_key)
            .first()
        )
        if intent is None:
            derived_attempt_key = uuid5(idempotency_key, 'payment-attempt-1')
            derived_hold_key = uuid5(idempotency_key, 'wallet-hold')
            has_orphan_attempt = PaymentAttempt.objects.using(using).filter(
                Q(order__customer=customer) | Q(checkout_intent__customer=customer),
                idempotency_key__in=[idempotency_key, derived_attempt_key],
            ).exists()
            has_orphan_hold = WalletHold.objects.using(using).filter(
                wallet__customer=customer,
                idempotency_key__in=[idempotency_key, derived_hold_key],
            ).exists()
            has_orphan_wallet_txn = WalletTransaction.objects.using(using).filter(
                wallet__customer=customer,
                idempotency_key=idempotency_key,
            ).exists()
            has_orphan_operation = PaymentProviderOperation.objects.using(using).filter(
                Q(payment_attempt__order__customer=customer)
                | Q(payment_attempt__checkout_intent__customer=customer),
                idempotency_key=idempotency_key,
            ).exists()
            if (
                has_orphan_attempt
                or has_orphan_hold
                or has_orphan_wallet_txn
                or has_orphan_operation
            ):
                return {
                    'state': 'reconciliation_required',
                    'order': None,
                    'intent': None,
                    'credited_amount_inclusive': None,
                }
            return {
                'state': 'not_found',
                'order': None,
                'intent': None,
                'credited_amount_inclusive': None,
            }

        linked_order = (
            Order.objects.using(using)
            .filter(checkout_intent=intent, customer=customer)
            .first()
        )
        if linked_order is not None:
            if intent.status != CheckoutIntent.Status.FULFILLED:
                return {
                    'state': 'reconciliation_required',
                    'order': None,
                    'intent': intent,
                    'credited_amount_inclusive': None,
                }
            return {
                'state': 'order_created',
                'order': linked_order,
                'intent': intent,
                'credited_amount_inclusive': None,
            }

        if intent.status == CheckoutIntent.Status.FULFILLED:
            return {
                'state': 'reconciliation_required',
                'order': None,
                'intent': intent,
                'credited_amount_inclusive': None,
            }

        has_payment_events = PaymentEvent.objects.using(using).filter(
            checkout_intent=intent,
        ).exists()
        has_captured_or_authorized_attempt = PaymentAttempt.objects.using(using).filter(
            checkout_intent=intent,
            status__in=[PaymentAttempt.Status.AUTHORIZED, PaymentAttempt.Status.CAPTURED],
        ).exists()
        has_unrecorded_captured_or_authorized_attempt = PaymentAttempt.objects.using(using).filter(
            checkout_intent=intent,
            status__in=[PaymentAttempt.Status.AUTHORIZED, PaymentAttempt.Status.CAPTURED],
            payment_events__isnull=True,
        ).exists()
        provider_order_ids = list(
            PaymentAttempt.objects.using(using)
            .filter(checkout_intent=intent)
            .exclude(provider_order_id__isnull=True)
            .exclude(provider_order_id='')
            .values_list('provider_order_id', flat=True)
        )
        webhook_match = Q(checkout_intent=intent) | Q(attempt__checkout_intent=intent)
        if provider_order_ids:
            webhook_match |= Q(provider_order_id__in=provider_order_ids)
        has_unresolved_webhook = RazorpayWebhookEvent.objects.using(using).filter(
            webhook_match,
            status__in=[
                RazorpayWebhookEvent.Status.RECEIVED,
                RazorpayWebhookEvent.Status.FAILED,
                RazorpayWebhookEvent.Status.RECONCILIATION_REQUIRED,
            ],
        ).exists()
        has_unknown_operation = PaymentProviderOperation.objects.using(using).filter(
            payment_attempt__checkout_intent=intent,
            status__in=[
                PaymentProviderOperation.Status.SUBMITTING,
                PaymentProviderOperation.Status.UNKNOWN,
                PaymentProviderOperation.Status.RECONCILIATION_REQUIRED,
            ],
        ).exists()
        has_uncertain_payment_evidence = (
            has_captured_or_authorized_attempt
            or has_unresolved_webhook
            or has_unknown_operation
        )
        has_any_payment_evidence = has_payment_events or has_uncertain_payment_evidence
        has_active_wallet_hold = WalletHold.objects.using(using).filter(
            checkout_intent=intent,
            status=WalletHold.Status.ACTIVE,
        ).exists()

        if intent.status == CheckoutIntent.Status.ACTIVE:
            if has_any_payment_evidence:
                return {
                    'state': 'reconciliation_required',
                    'order': None,
                    'intent': intent,
                    'credited_amount_inclusive': None,
                }
            return {
                'state': 'active_intent',
                'order': None,
                'intent': intent,
                'credited_amount_inclusive': None,
            }

        if intent.status in {
            CheckoutIntent.Status.WALLET_CREDITED,
            CheckoutIntent.Status.EXPIRED,
        }:
            credited_amount = confirmed_checkout_intent_wallet_credit_amount(
                intent_id=intent.pk,
                customer=customer,
                using=using,
            )
            if (
                credited_amount is not None
                and not has_unresolved_webhook
                and not has_unknown_operation
                and not has_active_wallet_hold
                and not has_unrecorded_captured_or_authorized_attempt
            ):
                return {
                    'state': 'wallet_credited',
                    'order': None,
                    'intent': intent,
                    'credited_amount_inclusive': credited_amount,
                }
            if intent.status == CheckoutIntent.Status.WALLET_CREDITED or has_any_payment_evidence:
                return {
                    'state': 'reconciliation_required',
                    'order': None,
                    'intent': intent,
                    'credited_amount_inclusive': None,
                }
            if has_active_wallet_hold:
                return {
                    'state': 'reconciliation_required',
                    'order': None,
                    'intent': intent,
                    'credited_amount_inclusive': None,
                }
            return {
                'state': 'expired',
                'order': None,
                'intent': intent,
                'credited_amount_inclusive': None,
            }

        if intent.status == CheckoutIntent.Status.STOCK_UNAVAILABLE:
            if has_any_payment_evidence or has_active_wallet_hold:
                return {
                    'state': 'reconciliation_required',
                    'order': None,
                    'intent': intent,
                    'credited_amount_inclusive': None,
                }
            return {
                'state': 'stock_unavailable',
                'order': None,
                'intent': intent,
                'credited_amount_inclusive': None,
            }

        return {
            'state': 'reconciliation_required',
            'order': None,
            'intent': intent,
            'credited_amount_inclusive': None,
        }
