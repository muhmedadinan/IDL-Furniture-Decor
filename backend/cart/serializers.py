from decimal import Decimal

from rest_framework import serializers

from catalog.constants import MAX_CART_ITEM_QUANTITY
from .models import CartItem
from catalog.models import Product
from catalog.pricing import calculate_product_price
from catalog.serializers import (
    CustomerProductCategorySerializer,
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

    class Meta:
        model = Product
        fields = (
            'id', 'name', 'slug', 'description', 'price', 'discount_percentage',
            'selling_price', 'savings_per_unit', 'category',
            'availability', 'maximum_quantity_per_customer', 'images',
        )

    def get_availability(self, obj):
        return 'in_stock' if obj.available_stock > 0 else 'out_of_stock'

    discount_percentage = serializers.DecimalField(
        max_digits=5, decimal_places=2, read_only=True,
    )
    selling_price = serializers.SerializerMethodField()
    savings_per_unit = serializers.SerializerMethodField()

    def get_selling_price(self, obj):
        return format(
            calculate_product_price(obj.price, obj.discount_percentage).selling_price,
            '.2f',
        )

    def get_savings_per_unit(self, obj):
        return format(
            calculate_product_price(obj.price, obj.discount_percentage).savings,
            '.2f',
        )


class CartItemReadSerializer(serializers.ModelSerializer):
    product = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()
    item_subtotal = serializers.SerializerMethodField()

    class Meta:
        model = CartItem
        fields = ('id', 'product', 'unit_price', 'quantity', 'item_subtotal')

    def get_product(self, obj):
        product = obj.product
        if not is_customer_visible_product(product):
            return None
        return CartProductSerializer(product, context=self.context).data

    def get_unit_price(self, obj):
        if not is_customer_visible_product(obj.product):
            return None
        return format(
            calculate_product_price(
                obj.product.price,
                obj.product.discount_percentage,
            ).selling_price,
            '.2f',
        )

    def get_item_subtotal(self, obj):
        if not is_customer_visible_product(obj.product):
            return None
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
    item_data = CartItemReadSerializer(items, many=True, context=context or {}).data
    total = sum(
        (
            calculate_product_price(
                item.product.price,
                item.product.discount_percentage,
            ).selling_price * item.quantity
            for item in items
            if is_customer_visible_product(item.product)
        ),
        start=Decimal('0.00'),
    )
    return {'id': cart.id, 'items': item_data, 'total': format(total, '.2f')}


