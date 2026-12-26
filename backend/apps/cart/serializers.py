from decimal import Decimal

from rest_framework import serializers

from apps.category.serializers import CustomerProductCategorySerializer
from apps.products.constants import MAX_CART_ITEM_QUANTITY
from .models import CartItem
from apps.products.models import Product
from apps.offers.services import resolve_product_unit_pricing
from apps.products.pricing import calculate_product_price
from apps.products.serializers import (
    ProductImageListSerializer,
)


def is_customer_visible_product(product):
    return bool(
        product.is_published
        and not product.is_deleted
        and product.category.is_active
        and not product.category.is_deleted
    )


class CartProductSerializer(serializers.ModelSerializer):
    category = CustomerProductCategorySerializer(read_only=True)
    images = ProductImageListSerializer(many=True, read_only=True)
    availability = serializers.SerializerMethodField()

    selling_price = serializers.SerializerMethodField()
    savings_per_unit = serializers.SerializerMethodField()
    final_price = serializers.SerializerMethodField()
    active_offer = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'description', 'price', 'discount_percentage',
            'selling_price', 'savings_per_unit', 'final_price', 'active_offer',
            'category', 'availability', 'maximum_quantity_per_customer', 'images',
        )

    def get_availability(self, obj):
        return 'in_stock' if obj.available_stock > 0 else 'out_of_stock'

    discount_percentage = serializers.DecimalField(
        max_digits=5, decimal_places=2, read_only=True,
    )

    def _resolved_price(self, obj):
        pricing_map = self.context.get('pricing_by_product_id') or {}
        return pricing_map.get(obj.pk)

    def get_selling_price(self, obj):
        resolved = self._resolved_price(obj)
        if resolved is not None:
            return format(resolved.base_selling_price, '.2f')
        return format(
            calculate_product_price(obj.price, obj.discount_percentage).selling_price,
            '.2f',
        )

    def get_savings_per_unit(self, obj):
        resolved = self._resolved_price(obj)
        if resolved is not None:
            return format(resolved.product_savings, '.2f')
        return format(
            calculate_product_price(obj.price, obj.discount_percentage).savings,
            '.2f',
        )

    def get_final_price(self, obj):
        resolved = self._resolved_price(obj)
        if resolved is not None:
            return format(resolved.final_unit_price, '.2f')
        return self.get_selling_price(obj)

    def get_active_offer(self, obj):
        resolved = self._resolved_price(obj)
        return resolved.offer if resolved is not None else None


class CartItemReadSerializer(serializers.ModelSerializer):
    product = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()
    final_price = serializers.SerializerMethodField()
    offer_discount_total = serializers.SerializerMethodField()
    active_offer = serializers.SerializerMethodField()
    item_subtotal = serializers.SerializerMethodField()

    class Meta:
        model = CartItem
        fields = (
            'id', 'product', 'unit_price', 'final_price',
            'offer_discount_total', 'active_offer', 'quantity', 'item_subtotal',
        )

    def _resolved_price(self, obj):
        pricing_map = self.context.get('pricing_by_product_id') or {}
        return pricing_map.get(obj.product_id)

    def get_product(self, obj):
        product = obj.product
        if not is_customer_visible_product(product):
            return None
        return CartProductSerializer(product, context=self.context).data

    def get_unit_price(self, obj):
        if not is_customer_visible_product(obj.product):
            return None
        resolved = self._resolved_price(obj)
        if resolved is not None:
            return format(resolved.final_unit_price, '.2f')
        return format(
            calculate_product_price(
                obj.product.price,
                obj.product.discount_percentage,
            ).selling_price,
            '.2f',
        )

    def get_final_price(self, obj):
        return self.get_unit_price(obj)

    def get_offer_discount_total(self, obj):
        if not is_customer_visible_product(obj.product):
            return None
        resolved = self._resolved_price(obj)
        if resolved is None:
            return '0.00'
        return format(
            (resolved.offer_discount_per_unit * obj.quantity).quantize(Decimal('0.01')),
            '.2f',
        )

    def get_active_offer(self, obj):
        if not is_customer_visible_product(obj.product):
            return None
        resolved = self._resolved_price(obj)
        return resolved.offer if resolved is not None else None

    def get_item_subtotal(self, obj):
        if not is_customer_visible_product(obj.product):
            return None
        resolved = self._resolved_price(obj)
        if resolved is not None:
            return format(
                (resolved.final_unit_price * obj.quantity).quantize(Decimal('0.01')),
                '.2f',
            )
        unit_price = calculate_product_price(
            obj.product.price,
            obj.product.discount_percentage,
        ).selling_price
        return format(unit_price * obj.quantity, '.2f')


class AddCartItemSerializer(serializers.Serializer):
    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_CART_ITEM_QUANTITY)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'product_id', 'quantity'})
        return attrs


class UpdateCartItemSerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_CART_ITEM_QUANTITY)

    def validate(self, attrs):
        reject_unknown_fields(self.initial_data, {'quantity'})
        return attrs


def reject_unknown_fields(data, allowed_fields):
    if hasattr(data, 'keys'):
        unknown_fields = set(data.keys()) - allowed_fields
        if unknown_fields:
            raise serializers.ValidationError({
                field: ['Unknown or unsupported field.']
                for field in sorted(unknown_fields)
            })


def serialize_cart(cart, context=None):
    items = list(
        cart.items.select_related('product', 'product__category')
        .prefetch_related('product__images')
        .order_by('id')
    )
    visible_products = [
        item.product for item in items if is_customer_visible_product(item.product)
    ]
    pricing_by_product_id = resolve_product_unit_pricing(visible_products)
    serializer_context = {
        **(context or {}),
        'pricing_by_product_id': pricing_by_product_id,
    }
    item_data = CartItemReadSerializer(items, many=True, context=serializer_context).data
    original_subtotal = Decimal('0.00')
    product_discount_total = Decimal('0.00')
    offer_discount_total = Decimal('0.00')
    total = Decimal('0.00')
    for item in items:
        if not is_customer_visible_product(item.product):
            continue
        price = pricing_by_product_id[item.product_id]
        original_subtotal += price.original_price * item.quantity
        product_discount_total += price.product_savings * item.quantity
        offer_discount_total += price.offer_discount_per_unit * item.quantity
        total += price.final_unit_price * item.quantity
    original_subtotal = original_subtotal.quantize(Decimal('0.01'))
    product_discount_total = product_discount_total.quantize(Decimal('0.01'))
    offer_discount_total = offer_discount_total.quantize(Decimal('0.01'))
    total = total.quantize(Decimal('0.01'))
    return {
        'id': cart.id,
        'items': item_data,
        'original_subtotal': format(original_subtotal, '.2f'),
        'product_discount_total': format(product_discount_total, '.2f'),
        'offer_discount_total': format(offer_discount_total, '.2f'),
        'total': format(total, '.2f'),
    }


