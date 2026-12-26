"""Authoritative active offer lookup and non-stacking product pricing helpers."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN

from django.db.models import Q
from django.utils import timezone

from apps.products.pricing import calculate_product_price

from .models import Offer


CENT = Decimal('0.01')
HUNDRED = Decimal('100.00')
ZERO = Decimal('0.00')
MIN_PAYABLE = Decimal('0.01')


@dataclass(frozen=True)
class ResolvedProductUnitPrice:
    """Authoritative GST-inclusive per-unit pricing after product and offer discounts."""

    original_price: Decimal
    discount_percentage: Decimal
    base_selling_price: Decimal
    product_savings: Decimal
    offer_id: int | None
    offer_name: str
    offer_discount_per_unit: Decimal
    final_unit_price: Decimal
    total_savings: Decimal
    effective_discount_percentage: Decimal
    offer: dict | None


def _compute_offer_discount(base_price, offer):
    """Return the capped discount amount for one offer on ``base_price``."""
    if base_price <= MIN_PAYABLE:
        return ZERO
    max_discount = (base_price - MIN_PAYABLE).quantize(CENT, rounding=ROUND_HALF_EVEN)
    if offer.discount_type == Offer.DiscountType.FIXED:
        raw_discount = Decimal(str(offer.discount_value))
    elif offer.discount_type == Offer.DiscountType.PERCENTAGE:
        raw_discount = base_price * Decimal(str(offer.discount_value)) / HUNDRED
    else:
        return ZERO
    discount = raw_discount.quantize(CENT, rounding=ROUND_HALF_EVEN)
    if discount <= ZERO:
        return ZERO
    return min(discount, max_discount)


def _normalize_now(now):
    current_time = now if now is not None else timezone.now()
    if timezone.is_naive(current_time):
        return timezone.make_aware(current_time, timezone.get_current_timezone())
    return current_time


def resolve_product_unit_pricing(products, now=None, using='default'):
    """Resolve authoritative per-unit pricing for each unique product without stacking.

    Precedence (all GST-inclusive, ``ROUND_HALF_EVEN`` to cents):
      1. ``product.price`` (original price)
      2. ``product.discount_percentage`` (via ``calculate_product_price``)
      3. Single best active Admin Offer targeting the product directly or its
         active, non-deleted category (largest discount; tie-break by newest
         ``starts_at``, then highest ``id``), keeping final unit price >= ₹0.01.
    """
    unique_products = []
    seen_product_ids = set()
    for product in products:
        if product is None or product.pk in seen_product_ids:
            continue
        seen_product_ids.add(product.pk)
        unique_products.append(product)
    if not unique_products:
        return {}

    current_time = _normalize_now(now)
    product_ids = seen_product_ids
    category_ids = {product.category_id for product in unique_products if product.category_id}

    target_filter = Q(eligible_products__in=product_ids)
    if category_ids:
        target_filter |= Q(
            eligible_categories__in=category_ids,
            eligible_categories__is_active=True,
            eligible_categories__is_deleted=False,
        )

    offers = list(
        Offer.objects.using(using)
        .filter(
            is_active=True,
            starts_at__lte=current_time,
            ends_at__gt=current_time,
        )
        .filter(target_filter)
        .prefetch_related('eligible_products', 'eligible_categories')
        .distinct()
    )

    offers_by_product_id = {}
    offers_by_category_id = {}
    for offer in offers:
        for product in offer.eligible_products.all():
            if product.pk in product_ids:
                offers_by_product_id.setdefault(product.pk, []).append(offer)
        for category in offer.eligible_categories.all():
            if (
                category.pk in category_ids
                and category.is_active
                and not category.is_deleted
            ):
                offers_by_category_id.setdefault(category.pk, []).append(offer)

    results = {}
    for product in unique_products:
        product_price = calculate_product_price(product.price, product.discount_percentage)
        original_price = product_price.original_price.quantize(CENT, rounding=ROUND_HALF_EVEN)
        base_price = product_price.selling_price
        product_savings = product_price.savings

        candidates = {}
        for offer in offers_by_product_id.get(product.pk, ()):
            candidates[offer.pk] = offer
        for offer in offers_by_category_id.get(product.category_id, ()):
            candidates[offer.pk] = offer

        best_offer = None
        best_discount = ZERO
        for offer in candidates.values():
            discount = _compute_offer_discount(base_price, offer)
            if discount <= ZERO:
                continue
            if (
                best_offer is None
                or discount > best_discount
                or (
                    discount == best_discount
                    and (offer.starts_at, offer.pk) > (best_offer.starts_at, best_offer.pk)
                )
            ):
                best_offer = offer
                best_discount = discount

        final_price = (base_price - best_discount).quantize(CENT, rounding=ROUND_HALF_EVEN)
        total_savings = (original_price - final_price).quantize(CENT, rounding=ROUND_HALF_EVEN)
        effective_pct = (
            (total_savings * HUNDRED / original_price).quantize(CENT, rounding=ROUND_HALF_EVEN)
            if original_price > ZERO
            else ZERO
        )

        offer_summary = None
        if best_offer is not None:
            offer_summary = {
                'id': best_offer.pk,
                'name': best_offer.name,
                'description': best_offer.description,
                'discount_type': best_offer.discount_type,
                'discount_value': format(best_offer.discount_value, '.2f'),
                'discount_amount': format(best_discount, '.2f'),
                'final_price': format(final_price, '.2f'),
                'total_savings': format(total_savings, '.2f'),
                'effective_discount_percentage': format(effective_pct, '.2f'),
            }

        results[product.pk] = ResolvedProductUnitPrice(
            original_price=original_price,
            discount_percentage=product_price.discount_percentage,
            base_selling_price=base_price,
            product_savings=product_savings,
            offer_id=best_offer.pk if best_offer is not None else None,
            offer_name=best_offer.name if best_offer is not None else '',
            offer_discount_per_unit=best_discount,
            final_unit_price=final_price,
            total_savings=total_savings,
            effective_discount_percentage=effective_pct,
            offer=offer_summary,
        )

    return results


def get_active_offers_for_products(*, products, now=None, using='default'):
    """Resolve the single best active offer for each product without stacking.

    Preserves the existing storefront summary dict format while delegating all
    eligibility, category filtering, tie-breaking, and pricing logic to
    ``resolve_product_unit_pricing``.
    """
    pricing = resolve_product_unit_pricing(products=products, now=now, using=using)
    return {
        product_id: resolved.offer
        for product_id, resolved in pricing.items()
        if resolved.offer is not None
    }


def get_active_offer_for_product(*, product, now=None, using='default'):
    """Return the single best active offer summary for one product, or ``None``."""
    return get_active_offers_for_products(products=[product], now=now, using=using).get(product.pk)
